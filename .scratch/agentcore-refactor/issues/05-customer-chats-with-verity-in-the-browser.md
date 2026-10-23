# 05: Customer chats with Verity in the browser

**What to build:** A seeded Customer signs in to the React chat, asks a CloudOps question, and sees the reply stream in. They can start a New conversation at any time.

**Blocked by:** 04

**Status:** ready-for-agent

- [ ] The three seeded Customers have Cognito logins with a `customer_id` claim; there is no sign-up path
- [ ] The Chat API is API Gateway with a Cognito authorizer, in front of a response-streaming Lambda that invokes the Harness with actorId = the Customer and session = the Conversation, and streams SSE
- [ ] The Customer comes only from verified claims; a Customer named in the request body is ignored
- [ ] The React app is rebuilt as a chat: sign-in, streaming replies, New conversation, and a clear expired-session message. The pipeline timeline, agent cards and metrics footer are removed
- [ ] The frontend is hosted on S3 behind CloudFront
- [ ] Seam 3 unit tests: identity from claims and not the body, a new session ID per New conversation, Harness output framed as SSE events (Harness client faked)
