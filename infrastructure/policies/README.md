# Deployer IAM policies (task 17.2)

These two customer managed policies give the person or role that runs
`sam deploy` (and uploads the frontend) the permissions this stack needs in
`ap-south-1`, and nothing for other projects or regions.

| File | Covers |
|---|---|
| `deployer-policy.json` | CloudFormation (stacks `kbdc-dev`, `kbdc-prod`, `aws-sam-cli-managed-default`, SAM transform), S3 (SAM artifact bucket, `kbdc-*-web-*` bucket and frontend upload), IAM roles `kbdc-<env>-*`, Lambda functions `kbdc-<env>-*`, API Gateway, CloudWatch Logs groups, CloudWatch alarms, `sts:GetCallerIdentity` |
| `deployer-policy-2.json` | KMS keys and `alias/kbdc-<env>-*`, Secrets Manager `kbdc/<env>/*` (create and manage, **no read**), DynamoDB tables `kbdc-<env>-*` (control plane only), WAF web ACL `kbdc-<env>-*`, CloudFront distribution, OAC, response headers policy and invalidations |

Attach **both**. They are split because one customer managed policy may hold at
most 6,144 characters (whitespace not counted); together they are about 9,000.

## Region rule

Each file starts with the same explicit deny:

```json
{ "Effect": "Deny", "NotAction": ["iam:*", "cloudfront:*", "sts:*"], "Resource": "*",
  "Condition": { "StringNotEquals": { "aws:RequestedRegion": "ap-south-1" } } }
```

Every regional service is therefore blocked outside `ap-south-1`. IAM,
CloudFront and STS are global services whose API calls are made to the
`us-east-1` endpoint, so a region condition would block them; they are
exempt from the deny and scoped by resource instead. All regional ARNs in the
allow statements are also pinned to `ap-south-1`.

## What is deliberately not included

- Reading secret values (`secretsmanager:GetSecretValue`) and putting the
  WhatsApp provider credentials. Setting secret values is an operator step
  (docs/DEPLOYMENT.md, task 17.4).
- DynamoDB data access (`PutItem`, `Query`, ...). Seeding `dev` and the
  super-admin bootstrap need separate operator permissions.
- IAM users, access keys, or any managed policy other than
  `AWSLambdaBasicExecutionRole` and `AmazonAPIGatewayPushToCloudWatchLogs`.
- SNS (no notifications, OD-18).

## Known limits

- CloudFront distribution IDs and KMS key IDs are random, so those statements
  use `distribution/*` and `key/*` (KMS limited to `ap-south-1`). Tag
  conditions (`aws:ResourceTag/project = kbdc`) could narrow them further.
- `kbdc-*-web-*` S3 names are global; the account ID in the bucket name keeps
  it unique, but the policy cannot pin the account in S3 ARNs.
- Account IDs in ARNs are `*`; the policies apply only in the account they
  are attached to.
- The policies have **not** been tested against AWS (no AWS calls were made).
  Before the first deploy, run IAM Access Analyzer policy validation
  (`aws accessanalyzer validate-policy --policy-type IDENTITY_POLICY
  --policy-document file://deployer-policy.json --region ap-south-1`, a
  read-only call). If a deploy then fails with `AccessDenied`, the
  CloudFormation event names the missing action; add it to the matching
  statement, scoped the same way.
