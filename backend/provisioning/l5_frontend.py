"""Layer 5: the React chat on a private S3 bucket behind CloudFront.

    python -m provisioning.l5_frontend up|down

Needs l5_chat_api. `up` builds the frontend, uploads it, and writes `config.json` (API URL and
Cognito IDs) beside it so the same build works for any deployment. Re-run `up` to publish changes.
"""

import json
import mimetypes
import subprocess
import sys
import time
from pathlib import Path

import boto3

from provisioning.common import (
    Step,
    delete_param,
    get_param,
    ignore_client_error,
    param_name,
    put_param,
    region,
    run_create,
    run_teardown,
    ssm_client,
    wait_until,
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent.parent / "frontend"
COMMENT = "verity-frontend"  # tags our distribution and OAC so reruns find them


def _p(name: str) -> str:
    return param_name("l5", name)


def config_json(api_url: str, pool_id: str, client_id: str) -> str:
    return json.dumps({"apiUrl": api_url, "userPoolId": pool_id, "clientId": client_id})


class FrontendLayer:
    def __init__(self, ssm=None):
        self.region = region()
        self.ssm = ssm or ssm_client()
        self.s3 = boto3.client("s3", region_name=self.region)
        self.cf = boto3.client("cloudfront")
        self.account = boto3.client(
            "sts", region_name=self.region
        ).get_caller_identity()["Account"]
        self.bucket = f"verity-frontend-{self.account}-{self.region}"

    # ---- bucket -----------------------------------------------------------------------------

    def create_bucket(self) -> None:
        kwargs = {}
        if self.region != "us-east-1":
            kwargs["CreateBucketConfiguration"] = {"LocationConstraint": self.region}
        with ignore_client_error("BucketAlreadyOwnedByYou"):
            self.s3.create_bucket(Bucket=self.bucket, **kwargs)
        self.s3.put_public_access_block(
            Bucket=self.bucket,
            PublicAccessBlockConfiguration={
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            },
        )
        put_param(self.ssm, _p("frontend_bucket"), self.bucket)

    def delete_bucket(self) -> None:
        with ignore_client_error("NoSuchBucket"):
            for page in self.s3.get_paginator("list_objects_v2").paginate(
                Bucket=self.bucket
            ):
                objects = [{"Key": o["Key"]} for o in page.get("Contents", [])]
                if objects:
                    self.s3.delete_objects(
                        Bucket=self.bucket, Delete={"Objects": objects}
                    )
            self.s3.delete_bucket(Bucket=self.bucket)
        delete_param(self.ssm, _p("frontend_bucket"))

    # ---- CloudFront -------------------------------------------------------------------------

    def _oac(self) -> str | None:
        for o in self.cf.list_origin_access_controls()["OriginAccessControlList"].get(
            "Items", []
        ):
            if o["Name"] == COMMENT:
                return o["Id"]
        return None

    def _distribution(self) -> dict | None:
        for page in self.cf.get_paginator("list_distributions").paginate():
            for d in page.get("DistributionList", {}).get("Items", []):
                if d["Comment"] == COMMENT:
                    return d
        return None

    def create_distribution(self) -> None:
        oac = (
            self._oac()
            or self.cf.create_origin_access_control(
                OriginAccessControlConfig={
                    "Name": COMMENT,
                    "OriginAccessControlOriginType": "s3",
                    "SigningBehavior": "always",
                    "SigningProtocol": "sigv4",
                }
            )["OriginAccessControl"]["Id"]
        )
        dist = self._distribution()
        if dist is None:
            dist = self.cf.create_distribution(
                DistributionConfig={
                    "CallerReference": f"{COMMENT}-{int(time.time())}",
                    "Comment": COMMENT,
                    "Enabled": True,
                    "DefaultRootObject": "index.html",
                    "Origins": {
                        "Quantity": 1,
                        "Items": [
                            {
                                "Id": "s3",
                                "DomainName": f"{self.bucket}.s3.{self.region}.amazonaws.com",
                                "OriginAccessControlId": oac,
                                "S3OriginConfig": {"OriginAccessIdentity": ""},
                            }
                        ],
                    },
                    "DefaultCacheBehavior": {
                        "TargetOriginId": "s3",
                        "ViewerProtocolPolicy": "redirect-to-https",
                        "Compress": True,
                        # Managed CachingOptimized
                        "CachePolicyId": "658327ea-f89d-4fab-a63d-7e88639e58f6",
                    },
                }
            )["Distribution"]
        self.s3.put_bucket_policy(
            Bucket=self.bucket,
            Policy=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Principal": {"Service": "cloudfront.amazonaws.com"},
                            "Action": "s3:GetObject",
                            "Resource": f"arn:aws:s3:::{self.bucket}/*",
                            "Condition": {
                                "StringEquals": {"AWS:SourceArn": dist["ARN"]}
                            },
                        }
                    ],
                }
            ),
        )
        put_param(self.ssm, _p("distribution_id"), dist["Id"])
        put_param(self.ssm, _p("frontend_url"), f"https://{dist['DomainName']}")

    def delete_distribution(self) -> None:
        dist = self._distribution()
        if dist is not None:
            config = self.cf.get_distribution_config(Id=dist["Id"])
            if config["DistributionConfig"]["Enabled"]:
                config["DistributionConfig"]["Enabled"] = False
                self.cf.update_distribution(
                    Id=dist["Id"],
                    DistributionConfig=config["DistributionConfig"],
                    IfMatch=config["ETag"],
                )
            wait_until(
                lambda: (
                    self.cf.get_distribution(Id=dist["Id"])["Distribution"]["Status"]
                    == "Deployed"
                ),
                "the distribution to disable",
                timeout=1200,
                interval=20,
            )
            etag = self.cf.get_distribution(Id=dist["Id"])["ETag"]
            self.cf.delete_distribution(Id=dist["Id"], IfMatch=etag)
        oac = self._oac()
        if oac is not None:
            etag = self.cf.get_origin_access_control(Id=oac)["ETag"]
            with ignore_client_error("OriginAccessControlInUse"):
                self.cf.delete_origin_access_control(Id=oac, IfMatch=etag)
        for name in ("distribution_id", "frontend_url"):
            delete_param(self.ssm, _p(name))

    # ---- site -------------------------------------------------------------------------------

    def publish_site(self) -> None:
        api_url = get_param(self.ssm, _p("api_url"))
        pool_id = get_param(self.ssm, param_name("l3", "user_pool_id"))
        client_id = get_param(self.ssm, _p("web_client_id"))
        if not (api_url and pool_id and client_id):
            raise RuntimeError("no Chat API in SSM: run provisioning.l5_chat_api up")
        subprocess.run(["npm", "ci"], cwd=FRONTEND_DIR, check=True)
        subprocess.run(["npm", "run", "build"], cwd=FRONTEND_DIR, check=True)
        dist = FRONTEND_DIR / "dist"
        (dist / "config.json").write_text(config_json(api_url, pool_id, client_id))
        for path in dist.rglob("*"):
            if path.is_file():
                key = path.relative_to(dist).as_posix()
                content_type = (
                    mimetypes.guess_type(key)[0] or "application/octet-stream"
                )
                # config.json must never be stale; hashed assets are immutable
                cache = (
                    "no-cache"
                    if key in ("index.html", "config.json")
                    else "max-age=31536000"
                )
                self.s3.upload_file(
                    str(path),
                    self.bucket,
                    key,
                    ExtraArgs={"ContentType": content_type, "CacheControl": cache},
                )
        self.cf.create_invalidation(
            DistributionId=get_param(self.ssm, _p("distribution_id")),
            InvalidationBatch={
                "CallerReference": str(time.time()),
                "Paths": {"Quantity": 1, "Items": ["/*"]},
            },
        )
        print(f"frontend: {get_param(self.ssm, _p('frontend_url'))}")

    def steps(self) -> list[Step]:
        return [
            Step("frontend bucket", self.create_bucket, self.delete_bucket),
            Step(
                "CloudFront distribution",
                self.create_distribution,
                self.delete_distribution,
            ),
            Step(
                "site", self.publish_site, lambda: None
            ),  # the bucket teardown empties it
        ]


def up(ssm=None) -> None:
    run_create(FrontendLayer(ssm).steps())


def down(ssm=None) -> None:
    run_teardown(FrontendLayer(ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l5_frontend up|down")
    {"up": up, "down": down}[action]()
