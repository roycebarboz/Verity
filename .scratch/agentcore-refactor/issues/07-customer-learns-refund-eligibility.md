# 07: Customer learns whether they can get a refund

**What to build:** A Customer asks whether they can get a refund and gets the right answer for their plan. Where they are eligible, they're told the amount, calculated from the annual price divided by 12.

**Blocked by:** 06

**Status:** ready-for-agent

- [ ] The Refund agent is deployed and registered, with `refund_policy(question)` (KB retrieve limited to policy docs) and `check_eligible(identity)`
- [ ] `check_eligible` applies the refund policy: monthly never; annual within 12 months for unused full months; overage, setup and add-on charges excluded; accounts suspended under the acceptable use policy not eligible. It returns eligibility, a reason, the months remaining and the annual price
- [ ] The Harness uses the Code interpreter for the amount and delegates to both the Account and Refund agents as needed
- [ ] Seam 1 tests: monthly → not eligible; annual 8 months in → eligible, 4 months, $1,796.40; annual 13 months in → outside the window; overage excluded
- [ ] Demo: all three seeded Customers get the right answer through the chat
