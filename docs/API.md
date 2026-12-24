# API of Public budget explorer

Create a key on the account page and send it as `Authorization: Bearer <key>`. Errors have a `code` and a `message` that can be shown to people. A running service describes every field at `/docs`.

| Status | Meaning |
|---|---|
| 202 | Accepted; the result follows in the background |
| 401, 403 | Not signed in, or not allowed |
| 402 | A limit of the plan is reached |
| 404 | Not found, also for things of other customers |
| 409 | Somebody else changed it first |
| 422 | The input cannot be used; the message says why |
| 429 | Too many requests; `Retry-After` says how long to wait |

## Public budget explorer

| Route | What it does |
|---|---|
| `GET /api/v1/public-budget-explorer/currencies` | The currencies a budget can have. The currency only changes how amounts are shown. |
| `POST /api/v1/public-budget-explorer/budgets` | A CSV of up to 5 MB with a department column, and a year column with budgeted or actual amounts, or one column per year. It is read in the background: read the budget until its status is no longer `reading`. |
| `GET /api/v1/public-budget-explorer/budgets` | List Budgets |
| `POST /api/v1/public-budget-explorer/budgets/example` | The invented budget of a city, to try the product with. |
| `GET /api/v1/public-budget-explorer/budgets/{budget_id}` | Get Budget |
| `DELETE /api/v1/public-budget-explorer/budgets/{budget_id}` | Deletes its lines and questions too. |
| `GET /api/v1/public-budget-explorer/budgets/{budget_id}/overview` | Budgeted and actual totals of every year, and the names of the departments. |
| `GET /api/v1/public-budget-explorer/budgets/{budget_id}/breakdown` | The 500 largest amounts of one year. |
| `GET /api/v1/public-budget-explorer/budgets/{budget_id}/comparison` | The change of each group between two years, the largest first. |
| `GET /api/v1/public-budget-explorer/budgets/{budget_id}/lines` | The lines of the file with their row numbers. `search` looks in all three names. |
| `POST /api/v1/public-budget-explorer/budgets/{budget_id}/questions` | Without AI the answer is in the reply. With AI, read the question until its status is no longer `working`. The newest 200 questions of a budget are kept. |
| `GET /api/v1/public-budget-explorer/budgets/{budget_id}/questions` | List Questions |
| `GET /api/v1/public-budget-explorer/questions/{question_id}` | Get Answer |
| `DELETE /api/v1/public-budget-explorer/questions/{question_id}` | Delete Question |

## Sign in

| Route | What it does |
|---|---|
| `POST /api/v1/auth/register` | Create an account and an organization. Always answers the same, also when the address is known. |
| `POST /api/v1/auth/verify` | Confirm an email address with the token from the message. |
| `POST /api/v1/auth/login` | Sign in and get the session cookie. |
| `POST /api/v1/auth/logout` | End this session. |
| `POST /api/v1/auth/request-reset` | Send a link for a new password, if the account exists. |
| `POST /api/v1/auth/reset` | Choose a new password with the token from the message. Ends every session. |
| `POST /api/v1/auth/accept-invitation` | Join an organization with the token from the invitation. |

## Account

| Route | What it does |
|---|---|
| `GET /api/v1/account/me` | Who is signed in, and for which organization. |
| `GET /api/v1/account/members` | The people in your organization. |
| `POST /api/v1/account/invitations` | Invite somebody by email. Needs the admin role. |
| `DELETE /api/v1/account/members/{user_id}` | Remove somebody from your organization. Needs the admin role. |
| `GET /api/v1/account/api-keys` | Your organization's API keys, without the keys themselves. |
| `POST /api/v1/account/api-keys` | Create a key for your own programs. It is shown only once. |
| `DELETE /api/v1/account/api-keys/{key_id}` | Make a key useless at once. |
| `GET /api/v1/account/ai-usage` | AI cost of your organization this month, and its limit. |
| `GET /api/v1/account/history` | The latest 100 changes to members, keys and plan. |
| `GET /api/v1/products` | The products of this service. |
