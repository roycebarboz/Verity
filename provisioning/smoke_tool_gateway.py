"""Check the deployed Tool gateway: search_kb works with a valid token and is refused without.

python -m provisioning.smoke_tool_gateway
"""

import base64
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

import boto3

from provisioning.common import get_param, param_name, region, ssm_client


def _post(url: str, body: dict, headers: dict) -> tuple[int, dict | str]:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers}
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def main() -> int:
    ssm = ssm_client()

    def p(name: str) -> str | None:
        return get_param(ssm, param_name("l3", name))

    client = boto3.client("cognito-idp", region_name=region()).describe_user_pool_client(
        UserPoolId=p("user_pool_id"), ClientId=p("gateway_client_id")
    )["UserPoolClient"]
    basic = base64.b64encode(f"{client['ClientId']}:{client['ClientSecret']}".encode()).decode()
    form = urllib.parse.urlencode({"grant_type": "client_credentials", "scope": p("gateway_scope")})
    req = urllib.request.Request(
        p("token_endpoint"),
        data=form.encode(),
        headers={
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    token = json.loads(urllib.request.urlopen(req, timeout=30).read())["access_token"]

    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "kb-tools___search_kb",
            "arguments": {"query": "how do I rotate an API key"},
        },
    }
    url = p("gateway_url")
    ok_status, ok_body = _post(url, call, {"Authorization": f"Bearer {token}"})
    print("with token:", ok_status, str(ok_body)[:300])
    bad_status, _ = _post(url, call, {})
    print("without token:", bad_status)
    bad_status2, _ = _post(url, call, {"Authorization": "Bearer not-a-real-token"})
    print("forged token:", bad_status2)
    return 0 if ok_status == 200 and bad_status in (401, 403) and bad_status2 in (401, 403) else 1


if __name__ == "__main__":
    sys.exit(main())
