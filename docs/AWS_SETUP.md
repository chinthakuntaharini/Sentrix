# Sentrix AWS setup

Sentrix runs fully offline (`DATABASE_MODE=local`). AWS is only needed for cloud
history (DynamoDB), evidence images (S3), sign-in (Cognito) and the hosted
website (Lambda + API Gateway).

## Who needs which permissions

| Identity | Where it lives | Policy file | Purpose |
|---|---|---|---|
| `sentrix-setup` IAM user (you, the owner) | Your own PC only | `aws/iam/sentrix-setup-deploy-policy.json` | One-time: create tables and bucket, deploy the website |
| `sentrix-desktop` IAM user | Each installed desktop app (`.env`) | `aws/iam/sentrix-desktop-runtime-policy.json` | Day-to-day: read/write detections, upload evidence |
| `SentrixLambdaExecutionRole` IAM role | The Lambda function (no keys) | `aws/iam/sentrix-lambda-role-policy.json` | The live website reading the same tables and bucket |
| Cognito sign-in | Nobody | none | Sign-up, sign-in and password reset are public Cognito APIs; they need the pool and client ID only, never AWS keys |

In every policy file replace `ACCOUNT_ID` with your 12-digit account ID, and
`us-east-1` / `sentrix-vehicle-captures` if you use another region or bucket.

The runtime policy deliberately has **no** `CreateTable` or `CreateBucket`:
create everything once with the setup user (`python setup_aws_cloud_db.py`),
then install customer machines with the runtime user only.

## Step by step

1. **Create the IAM users** (AWS Console → IAM → Users → Create user). Do not
   give them console access. Attach the policy from the table by choosing
   *Attach policies directly → Create policy → JSON* and pasting the file.
2. **Create an access key** for each user (user → *Security credentials* →
   *Create access key* → *Application running outside AWS*). Save the secret:
   AWS shows it once.
3. **Provision the cloud** from your PC with the setup user's key:
   ```
   python setup_aws_cloud_db.py
   python deploy_to_aws_cli.py
   ```
4. **Configure each desktop install** with the runtime user's key, using one of:
   - `.env` in the Sentrix folder (the installer creates it from `.env.example`):
     ```
     AWS_REGION=us-east-1
     AWS_ACCESS_KEY_ID=AKIA...
     AWS_SECRET_ACCESS_KEY=...
     ```
   - or `%USERPROFILE%\.aws\credentials` (what `aws configure` writes; you can
     also create it by hand without the AWS CLI):
     ```
     [default]
     aws_access_key_id = AKIA...
     aws_secret_access_key = ...
     region = us-east-1
     ```
   Sentrix uses keys from Settings/`.env` when set, otherwise boto3's standard
   lookup (environment variables, then `~/.aws/credentials`).
   Also set `COGNITO_USER_POOL_ID` and `COGNITO_CLIENT_ID`. Create the user pool
   once in the Cognito console with a **public** app client (no client secret),
   because a secret shipped inside a desktop app is not secret.
5. **Lambda role.** `deploy_to_aws_cli.py` gives `SentrixLambdaExecutionRole`
   an inline policy (`SentrixDataAccess`) limited to the Sentrix tables and
   bucket named in your settings, plus `AWSLambdaBasicExecutionRole` for logs.
   Re-running it on a role made by an older version also detaches the
   account-wide `AmazonDynamoDBFullAccess` and `AmazonS3FullAccess` policies.
   `sentrix-lambda-role-policy.json` is the same policy for setting the role up
   by hand.

## Does the live website need the AWS CLI?

No. The website runs in AWS Lambda, which gets temporary credentials from its
execution role automatically, and `boto3` is built into the Lambda Python
runtime. Never put access keys in the Lambda environment variables.

The AWS CLI is not required anywhere: `deploy_to_aws_cli.py` uses `boto3`
despite its name. The CLI is only a convenience on your own PC
(`aws configure` to write the credentials file, `aws sts get-caller-identity`
to check which identity is active). Customer machines do not need it.

## Selling or sharing Sentrix

- **Never ship your own keys** in `.env`, in a zip, or in git. Anyone with the
  desktop key can read every detection and image in the bucket.
- **Each customer in their own AWS account (recommended).** The customer (or you,
  on their behalf) runs the setup steps in their account. Their data stays theirs
  and they pay for their own AWS usage.
- **One shared AWS account for many customers** needs per-user isolation, which
  the current code does not have: all installs share the same tables and see each
  other's data. Doing this properly means Cognito Identity Pools (temporary,
  per-user credentials instead of a long-lived key) plus per-tenant keys in the
  tables, which is a code change.
- **Rotate** access keys every 90 days and delete the key of any machine you stop
  supporting (IAM → user → *Security credentials*).
- Turn on **S3 Block Public Access** and default encryption for the evidence
  bucket, and set a lifecycle rule if images should expire.
