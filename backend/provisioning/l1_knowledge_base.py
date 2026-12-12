"""Layer 1: the 60 CloudOps docs in S3 and the Bedrock Knowledge Base built from them.

    python -m provisioning.l1_knowledge_base up|down

`up` is re-runnable: it re-syncs the docs (uploads changed files, removes deleted ones) and
starts a fresh ingestion job, so a doc change reaches the Knowledge Base by re-running it.
Needs the `provision` extras (opensearch-py, requests-aws4auth) to create the vector index.
"""

import hashlib
import json
import sys
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

from provisioning.common import (
    Step,
    delete_param,
    ignore_client_error,
    param_name,
    put_param,
    region,
    run_create,
    run_teardown,
    ssm_client,
    wait_until,
)

DOCS_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "kb"
DOCS_PREFIX = "kb/"
NAME = "verity-kb"
COLLECTION = "verity-kb"
ROLE_NAME = "verity-kb-role"
INDEX = "bedrock-knowledge-base-default-index"
EMBEDDING_MODEL = "amazon.titan-embed-text-v2:0"
EMBEDDING_DIMENSION = 1024  # Titan Text Embeddings V2


def _p(name: str) -> str:
    return param_name("l1", name)


class KnowledgeBaseLayer:
    def __init__(self, ssm=None):
        self.region = region()
        self.ssm = ssm or ssm_client()
        self.s3 = boto3.client("s3", region_name=self.region)
        self.iam = boto3.client("iam", region_name=self.region)
        self.aoss = boto3.client("opensearchserverless", region_name=self.region)
        self.agent = boto3.client("bedrock-agent", region_name=self.region)
        self.sts = boto3.client("sts", region_name=self.region)
        self.account = self.sts.get_caller_identity()["Account"]
        self.bucket = f"{NAME}-{self.account}-{self.region}"
        self.role_arn = f"arn:aws:iam::{self.account}:role/{ROLE_NAME}"

    # ---- S3 docs --------------------------------------------------------------------------

    def create_bucket(self) -> None:
        with ignore_client_error("BucketAlreadyOwnedByYou"):
            if self.region == "us-east-1":
                self.s3.create_bucket(Bucket=self.bucket)
            else:
                self.s3.create_bucket(
                    Bucket=self.bucket,
                    CreateBucketConfiguration={"LocationConstraint": self.region},
                )
        self.s3.put_public_access_block(
            Bucket=self.bucket,
            PublicAccessBlockConfiguration={
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            },
        )
        put_param(self.ssm, _p("docs_bucket"), self.bucket)

    def sync_docs(self) -> None:
        remote = {}
        for page in self.s3.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=DOCS_PREFIX
        ):
            for obj in page.get("Contents", []):
                remote[obj["Key"]] = obj["ETag"].strip('"')
        local = {f"{DOCS_PREFIX}{p.name}": p for p in sorted(DOCS_DIR.glob("*.md"))}
        for key, path in local.items():
            if remote.get(key) != hashlib.md5(path.read_bytes()).hexdigest():
                self.s3.upload_file(str(path), self.bucket, key)
        stale = [{"Key": k} for k in remote if k not in local]
        if stale:
            self.s3.delete_objects(Bucket=self.bucket, Delete={"Objects": stale})
        print(f"  {len(local)} docs synced, {len(stale)} removed")

    def delete_bucket(self) -> None:
        with ignore_client_error("NoSuchBucket"):
            for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket):
                objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
                if objs:
                    self.s3.delete_objects(Bucket=self.bucket, Delete={"Objects": objs})
            self.s3.delete_bucket(Bucket=self.bucket)
        delete_param(self.ssm, _p("docs_bucket"))

    # ---- OpenSearch Serverless vector store -------------------------------------------------

    def create_collection(self) -> None:
        # Public network access, so the vector index can be created from the operator's machine.
        # Reads and writes are still gated by the data access policy below.
        with ignore_client_error("ConflictException"):
            self.aoss.create_security_policy(
                name=f"{COLLECTION}-enc",
                type="encryption",
                policy=json.dumps(
                    {
                        "Rules": [
                            {"ResourceType": "collection", "Resource": [f"collection/{COLLECTION}"]}
                        ],
                        "AWSOwnedKey": True,
                    }
                ),
            )
        with ignore_client_error("ConflictException"):
            self.aoss.create_security_policy(
                name=f"{COLLECTION}-net",
                type="network",
                policy=json.dumps(
                    [
                        {
                            "Rules": [
                                {
                                    "ResourceType": "collection",
                                    "Resource": [f"collection/{COLLECTION}"],
                                },
                            ],
                            "AllowFromPublic": True,
                        }
                    ]
                ),
            )
        with ignore_client_error("ConflictException"):
            # No standby replicas: halves the minimum OCUs. This is a dev/demo setup, not HA.
            self.aoss.create_collection(
                name=COLLECTION, type="VECTORSEARCH", standbyReplicas="DISABLED"
            )

        def active() -> bool:
            details = self.aoss.batch_get_collection(names=[COLLECTION])["collectionDetails"]
            return bool(details) and details[0]["status"] == "ACTIVE"

        wait_until(active, "the OpenSearch Serverless collection", interval=15)
        details = self.aoss.batch_get_collection(names=[COLLECTION])["collectionDetails"][0]
        self.collection_arn = details["arn"]
        self.collection_endpoint = details["collectionEndpoint"]
        put_param(self.ssm, _p("collection_arn"), self.collection_arn)

    def delete_collection(self) -> None:
        details = self.aoss.batch_get_collection(names=[COLLECTION])["collectionDetails"]
        if details:
            self.aoss.delete_collection(id=details[0]["id"])
            wait_until(
                lambda: not self.aoss.batch_get_collection(names=[COLLECTION])["collectionDetails"],
                "the collection to delete",
            )
        for kind, name in (
            ("data", f"{COLLECTION}-access"),
            ("network", f"{COLLECTION}-net"),
            ("encryption", f"{COLLECTION}-enc"),
        ):
            with ignore_client_error("ResourceNotFoundException"):
                if kind == "data":
                    self.aoss.delete_access_policy(name=name, type=kind)
                else:
                    self.aoss.delete_security_policy(name=name, type=kind)
        delete_param(self.ssm, _p("collection_arn"))

    # ---- IAM ------------------------------------------------------------------------------

    def create_role(self) -> None:
        # aws:SourceArn can't be used on the trust policy: the KB doesn't exist yet at create time.
        trust = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": "bedrock.amazonaws.com"},
                    "Action": "sts:AssumeRole",
                    "Condition": {"StringEquals": {"aws:SourceAccount": self.account}},
                }
            ],
        }
        try:
            self.iam.create_role(RoleName=ROLE_NAME, AssumeRolePolicyDocument=json.dumps(trust))
        except ClientError as e:
            if e.response["Error"]["Code"] != "EntityAlreadyExists":
                raise
            self.iam.update_assume_role_policy(RoleName=ROLE_NAME, PolicyDocument=json.dumps(trust))
        policy = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": ["s3:GetObject", "s3:ListBucket"],
                    "Resource": [f"arn:aws:s3:::{self.bucket}", f"arn:aws:s3:::{self.bucket}/*"],
                },
                {
                    "Effect": "Allow",
                    "Action": ["bedrock:InvokeModel"],
                    "Resource": [
                        f"arn:aws:bedrock:{self.region}::foundation-model/{EMBEDDING_MODEL}"
                    ],
                },
                {
                    "Effect": "Allow",
                    "Action": ["aoss:APIAccessAll"],
                    "Resource": [self.collection_arn],
                },
            ],
        }
        self.iam.put_role_policy(
            RoleName=ROLE_NAME, PolicyName="verity-kb-access", PolicyDocument=json.dumps(policy)
        )
        data_access = [
            {
                "Rules": [
                    {
                        "ResourceType": "index",
                        "Resource": [f"index/{COLLECTION}/*"],
                        "Permission": [
                            "aoss:CreateIndex",
                            "aoss:DeleteIndex",
                            "aoss:UpdateIndex",
                            "aoss:DescribeIndex",
                            "aoss:ReadDocument",
                            "aoss:WriteDocument",
                        ],
                    },
                    {
                        "ResourceType": "collection",
                        "Resource": [f"collection/{COLLECTION}"],
                        "Permission": [
                            "aoss:CreateCollectionItems",
                            "aoss:DescribeCollectionItems",
                            "aoss:UpdateCollectionItems",
                        ],
                    },
                ],
                "Principal": [self.role_arn, self.sts.get_caller_identity()["Arn"]],
            }
        ]
        name = f"{COLLECTION}-access"
        try:
            self.aoss.create_access_policy(name=name, type="data", policy=json.dumps(data_access))
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConflictException":
                raise
            current = self.aoss.get_access_policy(name=name, type="data")["accessPolicyDetail"]
            with ignore_client_error("ValidationException"):  # "no changes detected"
                self.aoss.update_access_policy(
                    name=name,
                    type="data",
                    policyVersion=current["policyVersion"],
                    policy=json.dumps(data_access),
                )
        time.sleep(30)  # IAM and data access policies take a while to propagate

    def delete_role(self) -> None:
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role_policy(RoleName=ROLE_NAME, PolicyName="verity-kb-access")
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role(RoleName=ROLE_NAME)

    def create_index(self) -> None:
        from opensearchpy import OpenSearch, RequestsHttpConnection
        from requests_aws4auth import AWS4Auth

        creds = boto3.Session().get_credentials().get_frozen_credentials()
        auth = AWS4Auth(
            creds.access_key, creds.secret_key, self.region, "aoss", session_token=creds.token
        )
        client = OpenSearch(
            hosts=[{"host": self.collection_endpoint.replace("https://", ""), "port": 443}],
            http_auth=auth,
            use_ssl=True,
            verify_certs=True,
            connection_class=RequestsHttpConnection,
        )
        body = {
            "settings": {"index": {"knn": True}},
            "mappings": {
                "properties": {
                    "bedrock-knowledge-base-default-vector": {
                        "type": "knn_vector",
                        "dimension": EMBEDDING_DIMENSION,
                        "method": {"engine": "faiss", "name": "hnsw", "space_type": "l2"},
                    },
                    "AMAZON_BEDROCK_TEXT": {"type": "text"},
                    "AMAZON_BEDROCK_METADATA": {"type": "text"},
                }
            },
        }

        def ready() -> bool:
            try:
                if not client.indices.exists(index=INDEX):
                    client.indices.create(index=INDEX, body=body)
                client.search(index=INDEX, body={"query": {"match_all": {}}, "size": 0})
                return True
            except Exception as e:  # the access policy and the new index both take time to appear
                print(f"  waiting for the vector index: {type(e).__name__}")
                return False

        wait_until(ready, "the vector index", timeout=300)
        time.sleep(30)  # Bedrock reads the index through the control plane, which lags behind

    # ---- Knowledge Base ---------------------------------------------------------------------

    def _find_kb(self) -> str | None:
        for page in self.agent.get_paginator("list_knowledge_bases").paginate():
            for kb in page["knowledgeBaseSummaries"]:
                if kb["name"] == NAME:
                    return kb["knowledgeBaseId"]
        return None

    def create_kb(self) -> None:
        kb_id = self._find_kb()
        if kb_id is None:
            config = {
                "type": "VECTOR",
                "vectorKnowledgeBaseConfiguration": {
                    "embeddingModelArn": (
                        f"arn:aws:bedrock:{self.region}::foundation-model/{EMBEDDING_MODEL}"
                    ),
                    "embeddingModelConfiguration": {
                        "bedrockEmbeddingModelConfiguration": {"embeddingDataType": "FLOAT32"}
                    },
                },
            }
            storage = {
                "type": "OPENSEARCH_SERVERLESS",
                "opensearchServerlessConfiguration": {
                    "collectionArn": self.collection_arn,
                    "vectorIndexName": INDEX,
                    "fieldMapping": {
                        "vectorField": "bedrock-knowledge-base-default-vector",
                        "textField": "AMAZON_BEDROCK_TEXT",
                        "metadataField": "AMAZON_BEDROCK_METADATA",
                    },
                },
            }
            for attempt in range(5):
                try:
                    kb_id = self.agent.create_knowledge_base(
                        name=NAME,
                        roleArn=self.role_arn,
                        knowledgeBaseConfiguration=config,
                        storageConfiguration=storage,
                    )["knowledgeBase"]["knowledgeBaseId"]
                    break
                except self.agent.exceptions.ValidationException:
                    if attempt == 4:  # still propagating (IAM / index visibility); retry
                        raise
                    time.sleep(20 * (attempt + 1))
        wait_until(
            lambda: (
                self.agent.get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"]["status"]
                == "ACTIVE"
            ),
            "the Knowledge Base",
            interval=15,
        )
        self.kb_id = kb_id
        put_param(self.ssm, _p("kb_id"), kb_id)

    def create_data_source(self) -> None:
        existing = self.agent.list_data_sources(knowledgeBaseId=self.kb_id)["dataSourceSummaries"]
        if existing:
            ds_id = existing[0]["dataSourceId"]
        else:
            ds_id = self.agent.create_data_source(
                knowledgeBaseId=self.kb_id,
                name=f"{NAME}-docs",
                dataDeletionPolicy="DELETE",
                dataSourceConfiguration={
                    "type": "S3",
                    "s3Configuration": {
                        "bucketArn": f"arn:aws:s3:::{self.bucket}",
                        "inclusionPrefixes": [DOCS_PREFIX],
                    },
                },
            )["dataSource"]["dataSourceId"]
        self.ds_id = ds_id
        put_param(self.ssm, _p("data_source_id"), ds_id)

    def ingest(self) -> None:
        job = self.agent.start_ingestion_job(knowledgeBaseId=self.kb_id, dataSourceId=self.ds_id)
        job_id = job["ingestionJob"]["ingestionJobId"]
        status = {"value": "STARTING"}

        def done() -> bool:
            info = self.agent.get_ingestion_job(
                knowledgeBaseId=self.kb_id, dataSourceId=self.ds_id, ingestionJobId=job_id
            )["ingestionJob"]
            status["value"] = info["status"]
            status["stats"] = info.get("statistics", {})
            return info["status"] in ("COMPLETE", "FAILED", "STOPPED")

        wait_until(done, "the ingestion job", interval=15)
        print(f"  ingestion {status['value']}: {status['stats']}")
        failed = status["stats"].get("numberOfDocumentsFailed", 0)
        if status["value"] != "COMPLETE" or failed:
            raise RuntimeError(
                f"ingestion job {job_id} ended {status['value']} with {failed} failed documents"
            )

    def delete_kb(self) -> None:
        kb_id = self._find_kb()
        if kb_id is None:
            return
        for ds in self.agent.list_data_sources(knowledgeBaseId=kb_id)["dataSourceSummaries"]:
            with ignore_client_error("ResourceNotFoundException"):
                self.agent.delete_data_source(
                    knowledgeBaseId=kb_id, dataSourceId=ds["dataSourceId"]
                )
        wait_until(
            lambda: not self.agent.list_data_sources(knowledgeBaseId=kb_id)["dataSourceSummaries"],
            "the data source to delete",
        )
        with ignore_client_error("ResourceNotFoundException"):
            self.agent.delete_knowledge_base(knowledgeBaseId=kb_id)

        def gone() -> bool:
            try:
                self.agent.get_knowledge_base(knowledgeBaseId=kb_id)
                return False
            except self.agent.exceptions.ResourceNotFoundException:
                return True

        wait_until(gone, "the Knowledge Base to delete")
        for name in ("kb_id", "data_source_id"):
            delete_param(self.ssm, _p(name))

    def steps(self) -> list[Step]:
        return [
            Step("docs bucket", self.create_bucket, self.delete_bucket),
            Step("docs synced to S3", self.sync_docs, lambda: None),
            Step("vector collection", self.create_collection, self.delete_collection),
            Step("Knowledge Base role", self.create_role, self.delete_role),
            Step("vector index", self.create_index, lambda: None),
            Step("Knowledge Base", self.create_kb, self.delete_kb),
            Step("data source", self.create_data_source, lambda: None),
            Step("ingestion", self.ingest, lambda: None),
        ]


def up(ssm=None) -> None:
    run_create(KnowledgeBaseLayer(ssm).steps())


def down(ssm=None) -> None:
    run_teardown(KnowledgeBaseLayer(ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l1_knowledge_base up|down")
    {"up": up, "down": down}[action]()
