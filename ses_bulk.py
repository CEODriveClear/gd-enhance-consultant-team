"""Amazon SES transport and provider readiness for bulk campaigns."""

import math
import re
import threading
import time
from urllib.parse import urlsplit


class SendError(Exception):
    def __init__(self, detail, outcome="unknown"):
        super().__init__(detail)
        self.outcome = outcome


class SesBulk:
    def __init__(self, settings):
        self.s = settings
        self._clients = {}
        self._checks = {}
        self._lock = threading.Lock()

    def client(self, service):
        with self._lock:
            if service not in self._clients:
                import boto3
                from botocore.config import Config

                self._clients[service] = boto3.client(
                    service, region_name=self.s.ses_region,
                    config=Config(connect_timeout=4, read_timeout=12, retries={"total_max_attempts": 1}),
                )
            return self._clients[service]

    def cached(self, name, ttl, load):
        stamp = time.monotonic()
        cached = self._checks.get(name)
        if cached and stamp - cached[0] < ttl:
            return cached[1]
        value = load()
        self._checks[name] = (stamp, value)
        return value

    def status(self):
        if not self.s.live:
            return {"ready": True, "demo": True, "sender": "demo@example.test", "cap": self.s.ses_daily_cap,
                    "rate": 20, "available": self.s.ses_daily_cap, "detail": "Demo sends are simulated."}
        result = {"ready": False, "demo": False, "sender": self.s.ses_from, "cap": 0, "rate": 0, "available": 0}
        s = self.s
        if not (s.ses_region and s.ses_from and s.ses_domain and s.ses_config_set and s.ses_event_queue
                and s.ses_topic and s.address):
            return {**result, "detail": "Configure the SES sender, feedback queue, and business mailing address."}
        try:
            issue = self.cached("setup", 60, self.check_setup)
            if issue:
                return {**result, "detail": issue}
            checked, account = self.cached("account", 25, lambda: (int(time.time()), self.client("sesv2").get_account()))
            if not account.get("ProductionAccessEnabled") or not account.get("SendingEnabled"):
                return {**result, "detail": "SES requires production access and enabled sending in this AWS region."}
            quota = account["SendQuota"]
            approved, sent = int(quota["Max24HourSend"]), math.ceil(quota["SentLast24Hours"])
            cap = min(s.ses_daily_cap, approved) if approved >= 0 else s.ses_daily_cap
            rate = min(s.ses_max_rate, float(quota["MaxSendRate"]))
            if cap < 1 or rate <= 0:
                return {**result, "detail": "SES has no sending capacity in this region."}
            return {**result, "ready": True, "cap": cap, "rate": rate, "checked": checked,
                    "available": max(0, approved - sent) if approved >= 0 else None,
                    "detail": "Amazon SES and event routing are configured."}
        except Exception:
            return {**result, "detail": "Could not verify AWS access, sending limits, or feedback routing."}

    def check_setup(self):
        import dns.resolver

        s = self.s
        from_domain = s.ses_from.rsplit("@", 1)[-1].lower()
        if from_domain != s.ses_domain:
            return "Use a From address on the configured SES domain."
        identity = self.client("sesv2").get_email_identity(EmailIdentity=s.ses_domain)
        dkim = identity.get("DkimAttributes", {})
        if not identity.get("VerifiedForSendingStatus") or dkim.get("Status") != "SUCCESS" or not dkim.get("SigningEnabled"):
            return "Verify the domain and publish its SES DKIM records."
        mail_from = identity.get("MailFromAttributes", {})
        if mail_from.get("MailFromDomainStatus") != "SUCCESS" or mail_from.get("BehaviorOnMxFailure") != "REJECT_MESSAGE":
            return "Verify the custom MAIL FROM MX and SPF records and set MX failure behavior to Reject message."
        mail_domain = mail_from.get("MailFromDomain", "").lower()
        if not mail_domain.endswith("." + s.ses_domain):
            return "Use a custom MAIL FROM subdomain of the verified sending domain."
        def txt(name):
            try:
                records = dns.resolver.resolve(name, "TXT", lifetime=3)
                return [b"".join(record.strings).decode("ascii", errors="replace") for record in records]
            except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
                return []

        spf = [value.lower().split() for value in txt(mail_domain) if value.lower().startswith("v=spf1 ")]
        if len(spf) != 1 or not {"include:amazonses.com", "+include:amazonses.com"}.intersection(spf[0]):
            return "Publish the SES SPF record on the custom MAIL FROM subdomain."
        dmarc = txt("_dmarc." + from_domain)
        policies = [record for record in dmarc if re.match(r"^v=DMARC1\s*;", record, re.I)]
        if len(policies) != 1 or not re.search(r"(?:^|;)\s*p\s*=\s*(?:none|quarantine|reject)\s*(?:;|$)", policies[0], re.I):
            return "Publish a single valid DMARC record for the sending domain."
        destinations = self.client("sesv2").get_configuration_set_event_destinations(
            ConfigurationSetName=s.ses_config_set)["EventDestinations"]
        events = {event for item in destinations if item.get("Enabled") and
                  item.get("SnsDestination", {}).get("TopicArn") == s.ses_topic
                  for event in item.get("MatchingEventTypes", [])}
        if not {"SEND", "DELIVERY", "BOUNCE", "COMPLAINT", "REJECT"}.issubset(events):
            return "Enable Send, Delivery, Bounce, Complaint, and Reject on the SES SNS destination."
        queue = self.client("sqs").get_queue_attributes(QueueUrl=s.ses_event_queue, AttributeNames=["QueueArn"])
        queue_arn = queue["Attributes"]["QueueArn"]
        sns = self.client("sns")
        subscriptions = sns.get_paginator("list_subscriptions_by_topic").paginate(TopicArn=s.ses_topic)
        for page in subscriptions:
            for subscription in page["Subscriptions"]:
                arn = subscription["SubscriptionArn"]
                if (subscription["Endpoint"] == queue_arn and subscription["Protocol"] == "sqs" and arn.startswith("arn:")):
                    attrs = sns.get_subscription_attributes(SubscriptionArn=arn)["Attributes"]
                    if attrs.get("RawMessageDelivery", "false") == "false" and not attrs.get("FilterPolicy"):
                        return ""
        return "Confirm the SNS subscription to the SES feedback queue with raw delivery and filtering disabled."

    def send(self, address, subject, body, unsubscribe_url, attempt_id):
        if not self.s.live:
            return f"demo-bulk-{attempt_id}"
        from botocore.exceptions import BotoCoreError, ClientError, EndpointConnectionError, NoCredentialsError

        copy = {"Subject": {"Data": subject, "Charset": "UTF-8"},
                "Body": {"Text": {"Data": body, "Charset": "UTF-8"}},
                "Headers": [{"Name": "List-Unsubscribe", "Value": f"<{unsubscribe_url}>"},
                            {"Name": "List-Unsubscribe-Post", "Value": "List-Unsubscribe=One-Click"}]}
        reply = {"ReplyToAddresses": [self.s.ses_reply_to]} if self.s.ses_reply_to else {}
        try:
            response = self.client("sesv2").send_email(
                FromEmailAddress=self.s.ses_from, Destination={"ToAddresses": [address]},
                Content={"Simple": copy}, ConfigurationSetName=self.s.ses_config_set,
                EmailTags=[{"Name": "crm_bulk_attempt", "Value": str(attempt_id)}], **reply,
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
            if status == 429 or code in {"TooManyRequestsException", "ThrottlingException", "LimitExceededException"}:
                raise SendError("SES throttled this request. Waiting before retrying.", "retry") from exc
            if code in {"AccountSuspendedException", "SendingPausedException", "MailFromDomainNotVerifiedException",
                        "NotFoundException", "AccessDeniedException", "AccessDenied", "UnrecognizedClientException",
                        "ExpiredTokenException", "InvalidClientTokenId"}:
                raise SendError("SES sending is unavailable. Check the account and sender setup.", "pause") from exc
            outcome = "failed" if 400 <= status < 500 else "unknown"
            raise SendError("SES rejected the email." if outcome == "failed" else "SES acceptance could not be verified.",
                            outcome) from exc
        except EndpointConnectionError as exc:
            raise SendError("Could not connect to SES. Waiting before retrying.", "retry") from exc
        except NoCredentialsError as exc:
            raise SendError("AWS credentials are unavailable.", "pause") from exc
        except BotoCoreError as exc:
            raise SendError("SES acceptance could not be verified.") from exc
        if not response.get("MessageId"):
            raise SendError("SES did not return a message ID.")
        return response["MessageId"]

    def receive(self):
        return self.client("sqs").receive_message(
            QueueUrl=self.s.ses_event_queue, MaxNumberOfMessages=10, WaitTimeSeconds=8,
            VisibilityTimeout=60,
        ).get("Messages", [])

    def acknowledge(self, message):
        self.client("sqs").delete_message(QueueUrl=self.s.ses_event_queue, ReceiptHandle=message["ReceiptHandle"])


def valid_feedback_queue(value):
    url = urlsplit(value)
    return (url.scheme == "https" and url.netloc == url.hostname and
            re.fullmatch(r"sqs\.[a-z0-9-]+\.amazonaws\.com(?:\.cn)?", url.hostname or "") and
            re.fullmatch(r"/[0-9]{12}/[A-Za-z0-9_-]{1,80}", url.path) and not (url.query or url.fragment))
