# 02: Knowledge base search behind the Tool gateway

**What to build:** A tool caller holding a valid machine token can search the CloudOps knowledge base through the Tool gateway and get relevant content with its source documents. A caller without a valid token is refused.

**Blocked by:** 01

**Status:** resolved

- [x] Provisioning syncs all 60 CloudOps docs to S3 and builds a Bedrock Knowledge Base; re-running it picks up doc changes; teardown removes it
- [x] Provisioning creates the Cognito user pool (self sign-up off), a machine client with the gateway scope, and the Tool gateway with a JWT authorizer limited to that client and scope
- [x] The KB Lambda serves `search_kb(query)`: one retrieve call, top results returned with their source document names
- [x] An MCP `tools/call search_kb` with a valid token returns results; without a valid token, client or scope it returns 403
- [x] Seam 1 unit tests cover the KB Lambda through the Gateway event shape with the Bedrock client stubbed
- [x] All IDs are published to SSM
