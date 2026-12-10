"""Read-only Azure account check. This script never creates resources."""

import json
import shutil
import subprocess


def main():
    if not shutil.which("az"):
        print("BLOCKED: Azure CLI is not installed. Use the tested local Docker demo.")
        return 2
    result = subprocess.run(["az", "account", "show", "-o", "json"], capture_output=True, text=True)
    if result.returncode:
        print("BLOCKED: No signed-in Azure subscription. No resources were created.")
        return 2
    account = json.loads(result.stdout)
    subscription = account["id"]
    result = subprocess.run(
        [
            "az",
            "rest",
            "--method",
            "get",
            "--url",
            f"https://management.azure.com/subscriptions/{subscription}?api-version=2022-12-01",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        print("BLOCKED: Unable to verify subscription spending protection.")
        return 2
    policies = json.loads(result.stdout).get("subscriptionPolicies", {})
    print("Spending limit:", policies.get("spendingLimit", "unknown"))
    print("Quota/offer:", policies.get("quotaId", "unknown"))
    if policies.get("spendingLimit") != "On":
        print("BLOCKED: Spending protection was not verified as On.")
        return 2
    print(
        "Read-only check complete. Confirm Azure for Students credit and free quotas in the portal before deployment."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
