"""Campaign drafts, send previews, test sends, and delivery reporting."""

import hashlib
import json

import campaign_metrics

from desk import AUDIENCE_CONTACTS, AUDIENCE_LIMIT, STEP_LIMIT, Invalid, address_for, channel_of, field, now, number
from offers import OFFER_FIELDS, write_sequence
from prospects import STAGE_SQL, criteria_scope, known_name
from providers import ProviderError
import segments
import prospect_scale as scale

GSM_BASIC = frozenset(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
GSM_EXTENDED = frozenset("\f^{}\\[~]|€")
TONES = {"direct", "friendly", "professional"}
CONTACT_PAGE_SIZE = 32
ELIGIBLE = "(c.channel='email' OR c.opted_in=1)"
CONTACT_COLUMNS = f"""c.id,c.address,c.name,p.name AS prospect_name,COALESCE(p.company,'') AS company,
    COALESCE(pp.niche_slug,'') AS niche_slug,
    CASE WHEN c.suppressed!=0 THEN 'suppressed' WHEN {ELIGIBLE} THEN 'eligible' ELSE 'needs_consent' END AS status"""


def sms_segments(text):
    gsm = all(char in GSM_BASIC or char in GSM_EXTENDED for char in text)
    units = [2 if char in GSM_EXTENDED else 1 for char in text] if gsm else [
        len(char.encode("utf-16-le")) // 2 for char in text
    ]
    single, multipart = (160, 153) if gsm else (70, 67)
    total = sum(units)
    if total <= single:
        return {"segments": 1, "units": total, "encoding": "GSM-7" if gsm else "UCS-2"}
    segments, used = 1, 0
    for unit in units:
        if used + unit > multipart:
            segments, used = segments + 1, 0
        used += unit
    return {"segments": segments, "units": total, "encoding": "GSM-7" if gsm else "UCS-2"}


class Campaigns:
    def __init__(self, desk):
        self.desk = desk
        self.s = desk.s

    def connections(self):
        s = self.s
        mb = self.desk.mailbox.status()
        if mb["configured"] or (not s.postmark_ready and mb["email"]):
            email_info = {
                "ready": not s.live or mb["configured"],
                "provider": f"{mb['provider']} (SMTP/IMAP)",
                "mode": "smtp",
                "sender": mb["email"],
                "reply_to": mb["email"],
            }
        else:
            email_info = {
                "ready": not s.live or self.desk.email_is_ready(),
                "provider": "Postmark",
                "mode": "postmark",
                "sender": s.email_from,
                "reply_to": s.email_reply_to,
            }
        return {
            "email": email_info,
            "sms": {"ready": not s.live or s.sms_ready, "provider": "Twilio"},
            "ai": {"ready": not s.live or bool(s.openai_key), "provider": "OpenAI"},
        }

    def drafts(self):
        with self.desk.db() as db:
            rows = db.execute(
                """SELECT id,updated,json_extract(payload,'$.name') AS name,
                          json_extract(payload,'$.channel') AS channel
                   FROM campaign_drafts WHERE campaign_id IS NULL ORDER BY updated DESC,id DESC LIMIT 100"""
            ).fetchall()
        return {"drafts": [dict(row) for row in rows], "connections": self.connections(), "origin": self.s.base_url}

    def draft(self, draft_id):
        with self.desk.db() as db:
            row = self.find_draft(db, draft_id)
        return {"id": row["id"], "version": row["version"], "payload": json.loads(row["payload"]),
                "campaign_id": row["campaign_id"]}

    def find_draft(self, db, draft_id):
        row = db.execute("SELECT * FROM campaign_drafts WHERE id=?", (draft_id,)).fetchone()
        if row is None:
            raise Invalid("This draft could not be found.")
        return row

    def draft_content(self, payload):
        if not isinstance(payload, dict):
            raise Invalid("Enter campaign details.")
        channel = channel_of(payload)
        limit = 1000 if channel == "sms" else 12000
        clean = {key: field(payload, key, size, False) for key, size in (
            ("name", 100), ("subject", 130), ("body", limit), ("starts", 40), ("stage", 20), ("brief", 1600),
            ("tone", 20),
        )}
        offer = payload.get("offer")
        if offer is not None and not isinstance(offer, dict):
            raise Invalid("Enter valid offer facts.")
        clean.update({
            "channel": channel, "list_id": number(payload, "list_id", 0),
            "recipient_limit": number(payload, "recipient_limit", 1, AUDIENCE_LIMIT[channel]),
            "after_contact_id": number(payload, "after_contact_id", 0),
            "window": self.desk.campaign_window(payload),
            "auto_reply": payload.get("auto_reply") is True, "auto_payment": payload.get("auto_payment") is True,
            "offer": {key: field(offer, key, size, False) for key, (size, _) in OFFER_FIELDS.items()} if offer else None,
            "confirm_proof": payload.get("confirm_proof") is True,
            "ai_followups": number({"ai_followups": 2, **payload}, "ai_followups", 0, STEP_LIMIT[channel]),
        })
        steps = payload.get("steps", [])
        if not isinstance(steps, list) or len(steps) > STEP_LIMIT[channel] or any(
            not isinstance(step, dict) for step in steps
        ):
            raise Invalid("Use a valid sequence for this channel.")
        clean["steps"] = [{"hours": number(step, "hours", 1, 1440), "body": field(step, "body", limit, False),
                           "subject": field(step, "subject", 130, False)} for step in steps]
        variant = payload.get("variant_b")
        if variant is not None:
            if not isinstance(variant, dict):
                raise Invalid("Use a valid variant B.")
            clean["variant_b"] = {"body": field(variant, "body", limit, False),
                                  "subject": field(variant, "subject", 130, False)}
        tracking = payload.get("tracking")
        if tracking is not None:
            if not isinstance(tracking, dict):
                raise Invalid("Use valid tracking settings.")
            clean["tracking"] = {key: tracking[key] for key in ("opens", "clicks") if isinstance(tracking.get(key), bool)}
        clean["segment_id"] = number({"segment_id": 0, **payload}, "segment_id", 0)
        if payload.get("criteria") is not None or "filters" in payload:
            clean["criteria"] = self.desk.prospect_criteria(payload.get("criteria", payload))
        clean["niche_sequences"] = self.desk.niche_sequences(payload, draft=True)
        return clean

    def save_draft(self, data):
        clean = self.draft_content(data.get("payload"))
        raw = json.dumps(clean, ensure_ascii=False)
        with self.desk.db(True) as db:
            draft_id = number(data, "draft_id", 0)
            if not draft_id:
                request_id = field(data, "request_id", 64)
                db.execute(
                    "INSERT OR IGNORE INTO campaign_drafts(request_id,payload,updated) VALUES (?,?,?)",
                    (request_id, raw, now()),
                )
                row = db.execute("SELECT * FROM campaign_drafts WHERE request_id=?", (request_id,)).fetchone()
                if row["payload"] != raw or row["campaign_id"]:
                    raise Invalid("This draft already exists. Reopen it from Campaigns.")
                return {"id": row["id"], "version": row["version"]}
            row = self.find_draft(db, draft_id)
            if row["campaign_id"]:
                raise Invalid("This draft has already been launched.")
            if row["payload"] == raw:
                return {"id": draft_id, "version": row["version"]}
            if row["version"] != number(data, "version"):
                raise Invalid("Someone updated this draft. Reopen it to use the latest version.")
            db.execute("UPDATE campaign_drafts SET payload=?,version=version+1,updated=? WHERE id=?",
                       (raw, now(), draft_id))
            return {"id": draft_id, "version": row["version"] + 1}

    def split_drafts(self, data):
        draft = self.draft_content(data.get("payload"))
        if draft["channel"] != "email":
            raise Invalid("Choose email to create drafts by niche and state.")
        token = field(data, "request_id", 40)
        with self.desk.db(True) as db:
            scope, clauses, args = self.desk.audience_source(db, draft, for_send=True)
            rows = db.execute(
                f"""SELECT COALESCE(pp.niche_slug,'') AS slug,MIN(NULLIF(pp.niche,'')) AS label,
                           COALESCE(pp.region,'') AS region {AUDIENCE_CONTACTS}{segments.where(clauses)}
                    GROUP BY slug,region ORDER BY slug,region LIMIT 51""", args,
            ).fetchall()
            if len(rows) > 50:
                raise Invalid("This audience spans more than 50 niche and state pairs. Narrow the filters and try again.")
            criteria = scope.get("criteria") or self.desk.prospect_criteria(draft)
            created = 0
            for row in rows:
                slug, region = row["slug"], row["region"]
                niche = segments.option_label("niche", slug, row["label"])
                place = segments.option_label("region", region)
                copy = draft["niche_sequences"].get(slug, {})
                saved = {**draft, "name": f"{niche} — {place}"[:100], "segment_id": 0,
                         "list_id": 0, "after_contact_id": 0, "niche_sequences": {},
                         "criteria": {**criteria, "filters": {**criteria["filters"], "niche": [slug], "region": [region]}},
                         "subject": copy.get("subject") or draft["subject"], "body": copy.get("body") or draft["body"],
                         "steps": copy.get("steps", draft["steps"]), "variant_b": None if copy else draft.get("variant_b")}
                pair = hashlib.sha256(json.dumps([slug, region]).encode()).hexdigest()[:12]
                created += db.execute("INSERT OR IGNORE INTO campaign_drafts(request_id,payload,updated) VALUES (?,?,?)",
                                      (f"split:{token}:{pair}", json.dumps(saved, ensure_ascii=False), now())).rowcount
        return {"created": created, "matched_pairs": len(rows), "launched": 0}

    def delete_draft(self, data):
        with self.desk.db(True) as db:
            row = self.find_draft(db, number(data, "draft_id"))
            if row["campaign_id"] or row["version"] != number(data, "version"):
                raise Invalid("This draft changed. Reopen it before discarding it.")
            db.execute("DELETE FROM campaign_drafts WHERE id=?", (row["id"],))

    def launch(self, data):
        draft_id, version = number(data, "draft_id"), number(data, "version")
        with self.desk.db(True) as db:
            row = self.find_draft(db, draft_id)
            if row["campaign_id"]:
                return {"campaign_id": row["campaign_id"], "duplicate": True}
            if version != row["version"]:
                raise Invalid("This draft changed. Reopen and review the latest version.")
            result = self.desk.queue_campaign(db, {
                **json.loads(row["payload"]), "request_id": f"campaign-draft:{row['request_id']}",
                "expected_recipients": number(data, "expected_recipients", 0, 10000),
                "audience_key": field(data, "audience_key", 64), "confirm_send": data.get("confirm_send"),
            })
            db.execute("UPDATE campaign_drafts SET campaign_id=? WHERE id=?", (result["campaign_id"], draft_id))
        return result

    def suggest(self, data):
        channel = channel_of(data)
        brief = field(data, "brief", 1600)
        tone = field(data, "tone", 20)
        if tone not in TONES:
            raise Invalid("Choose a tone.")
        count = number(data, "followups", 0, STEP_LIMIT[channel])
        ab = data.get("ab") is True
        offer = self.desk.offer_data(data) if data.get("offer") is not None else {}
        if not self.s.live:
            demo_offer = offer or {
                "outcome": "make progress on your next project", "first_step": "a short planning call",
                "quick_win": "List the one result that matters most this month", "proof": "",
                "turnaround": "", "effort": "",
            }
            sample = write_sequence(demo_offer, channel)
            extra = [
                "Hi {first_name}, would a quick conversation about the next step help?",
                "Hi {first_name}, if this is back on your list, I’m happy to help you get started.",
                "Hi {first_name}, I’ll leave this here for now. If the timing changes, just reply.",
            ]
            answer = {"subject": sample["subject"], "body": sample["body"],
                      "alternative_subject": "A quick question for {company}" if channel == "email" else "",
                      "alternative_body": "Hi {first_name}, is now a good time to discuss a next step?",
                      "followups": ([step["body"] for step in sample["steps"]] + extra)[:count]}
        else:
            if not self.s.openai_key:
                raise Invalid("Connect OpenAI to generate campaign copy.")
            try:
                answer = self.desk.providers.draft_campaign({
                    "channel": channel, "brief": brief, "tone": tone, "offer": offer,
                    "business": self.s.business, "followups": count, "variant_b": ab,
                })
            except (ProviderError, ValueError, TypeError, KeyError, AttributeError) as exc:
                raise Invalid("AI drafting is temporarily unavailable. Try again or write your own copy.") from exc
        if not isinstance(answer, dict) or not isinstance(answer.get("followups"), list) or len(answer["followups"]) != count:
            raise Invalid("AI returned an incomplete sequence. Try generating it again.")
        sequence = {
            "channel": channel, "subject": answer.get("subject"), "body": answer.get("body"),
            "steps": [{"hours": (index + 1) * 72, "body": value} for index, value in enumerate(answer["followups"])],
            "variant_b": {"body": answer.get("alternative_body"), "subject": answer.get("alternative_subject")} if ab else None,
        }
        subject, body, steps, variant = self.desk.campaign_content(sequence)
        return {"subject": subject, "body": body, "steps": steps, "variant_b": variant}

    def messages(self, channel, subject, body, steps, variant, who):
        copy = [(0, "A", subject, body)]
        if variant:
            copy.append((0, "B", variant["subject"], variant["body"]))
        for index, step in enumerate(steps, 1):
            copy.append((index, "A", step.get("subject", subject), step["body"]))
            if variant and variant["subject"] != subject and not step.get("subject"):
                copy.append((index, "B", variant["subject"], step["body"]))
        result = []
        for step, version, title, content in copy:
            row = self.desk.render(None, {**dict(who), "channel": channel, "kind": "followup" if step else "initial",
                                          "body": content, "subject": title}, preview=True)
            result.append({"step": step, "variant": version, "subject": row["subject"], "body": row["body"],
                           "sms": sms_segments(row["body"]) if channel == "sms" else None})
        return result

    def contact_page(self, data):
        after = number({"after": 0, **data}, "after", 0)
        with self.desk.db() as db:
            db.execute("BEGIN")
            scope, clauses, args = self.desk.audience_source(db, data)
            return self.list_contacts(db, scope, clauses, args, after)

    def segment_preview(self, data):
        after = number({"after": 0, **data}, "after", 0)
        criteria = self.desk.prospect_criteria(data.get("criteria", data))
        request = {**data, "channel": "email", "criteria": criteria}
        with self.desk.db() as db:
            db.execute("BEGIN")
            scope, clauses, args = self.desk.audience_source(db, request, allow_unfiltered=True)
            roster = self.list_contacts(db, scope, clauses, args, after)
            keys = scale.facet_keys(data, Invalid)
            if keys:
                selected = scope["criteria"]
                scoped, params = criteria_scope(selected, indexed=scale.indexed_search(db))
                if scope["stage"] and scope["stage"] != selected["stage"]:
                    scoped.append(f"{STAGE_SQL}=?")
                    params.append(scope["stage"])
                rollup = self.rollup_scope(db, scope)
                if rollup is not None and not self.conflicting_stages(scope):
                    roster["options"] = scale.facets(db, rollup, keys)
                else:
                    roster["options"] = segments.facet_options(db, scoped, params, selected["filters"], keys)
        return roster

    @staticmethod
    def conflicting_stages(scope):
        selected = (scope.get("criteria") or {}).get("stage")
        return bool(selected and scope["stage"] and scope["stage"] != selected)

    @staticmethod
    def rollup_scope(db, scope):
        if not scale.ready(db):
            return None
        if criteria := scope.get("criteria"):
            if criteria["q"] or criteria.get("engagement"):
                return None
            return {key: criteria[key] for key in ("list_id", "filters", "called")} | {
                "stage": criteria["stage"] or scope["stage"],
            }
        return {"list_id": scope["list_id"]}

    def list_contacts(self, db, scope, clauses, args, after=0):
        channel = args[0]
        population = AUDIENCE_CONTACTS + segments.where(clauses)
        rollup = self.rollup_scope(db, scope)
        if self.conflicting_stages(scope):
            excludes = dict.fromkeys(("channel_total", "eligible", "opted_out", "needs_consent"), 0)
            return {"contacts": [], "excludes": excludes, "prospect_total": 0, "niches": [], "next_contact": None}
        if rollup is not None:
            aud = dict(scale.audition(db, channel, rollup, include_orphans="criteria" not in scope))
            prospect_total = aud.pop("prospect_total") if "criteria" in scope else None
            if "prospect_total" in aud:
                aud.pop("prospect_total")
            excludes = aud
            if channel == "email":
                excludes["eligible"] = excludes["channel_total"] - excludes["opted_out"]
            excludes["needs_consent"] = excludes["channel_total"] - excludes["eligible"] - excludes["opted_out"]
            rollup_source, rollup_args = scale.scope(**rollup, contact_totals=True,
                                                   include_orphans="criteria" not in scope)
            niche_rows = db.execute(f"""
                SELECT COALESCE(d.niche_slug,'') AS slug,MIN(NULLIF(d.niche,'')) AS label,
                       SUM(s.{channel}_total) AS total {rollup_source} AND s.{channel}_total>0
                GROUP BY slug ORDER BY label COLLATE NOCASE
                """, rollup_args)
        else:
            excludes = dict(db.execute(
                f"""SELECT COUNT(*) AS channel_total,
                          COUNT(*) FILTER (WHERE c.suppressed=0 AND {ELIGIBLE}) AS eligible,
                          COUNT(*) FILTER (WHERE c.suppressed!=0) AS opted_out,
                          COUNT(*) FILTER (WHERE c.suppressed=0 AND NOT {ELIGIBLE}) AS needs_consent
                    {population}""", args,
            ).fetchone())
            niche_rows = db.execute(f"""SELECT COALESCE(pp.niche_slug,'') AS slug, MIN(NULLIF(pp.niche,'')) AS label,
                                        COUNT(*) AS total {population} GROUP BY slug ORDER BY label COLLATE NOCASE""", args)
            prospect_total = None
            if criteria := scope.get("criteria"):
                selected, params = criteria_scope(criteria, indexed=scale.indexed_search(db))
                extra, extra_args = segments.predicates(criteria["filters"])
                if scope["stage"] and scope["stage"] != criteria["stage"]:
                    selected.append(f"{STAGE_SQL}=?")
                    params.append(scope["stage"])
                prospect_total = db.execute("SELECT COUNT(*) " + segments.PROSPECT_SOURCE + segments.where(selected + extra),
                                            params + extra_args).fetchone()[0]
        rows = []
        if excludes["channel_total"]:
            if list_id := (scope.get("criteria") or scope)["list_id"]:
                base = AUDIENCE_CONTACTS.replace("FROM contacts c",
                    "FROM list_members picked CROSS JOIN contacts c ON c.id=picked.contact_id")
                rows = db.execute(
                    f"""SELECT {CONTACT_COLUMNS} {base}{segments.where(clauses)}
                        AND picked.list_id=? AND picked.contact_id>? ORDER BY picked.contact_id LIMIT ?""",
                    (*args, list_id, after, CONTACT_PAGE_SIZE + 1),
                ).fetchall()
            else:
                base = population.replace("FROM contacts c", "FROM contacts c NOT INDEXED") if rollup is not None else population
                rows = db.execute(f"SELECT {CONTACT_COLUMNS} {base} AND c.id>? ORDER BY c.id LIMIT ?",
                                  (*args, after, CONTACT_PAGE_SIZE + 1)).fetchall()
        contacts = [{"id": row["id"], "address": row["address"], "company": row["company"], "status": row["status"],
                     "name": known_name(row["prospect_name"]) or known_name(row["name"])}
                    for row in rows[:CONTACT_PAGE_SIZE]]
        niches = [{"value": row["slug"], "label": segments.option_label("niche", row["slug"], row["label"]),
                   "count": row["total"]} for row in niche_rows]
        return {"contacts": contacts, "excludes": excludes, "prospect_total": prospect_total, "niches": niches,
                "next_contact": contacts[-1]["id"] if len(rows) > CONTACT_PAGE_SIZE else None}

    def preview(self, data):
        channel = channel_of(data)
        subject, body, steps, variant = self.desk.campaign_content(data)
        overrides = self.desk.niche_sequences(data)
        if data.get("offer") is not None:
            self.desk.offer_data(data)
        window = self.desk.campaign_window(data)
        first = self.desk.first_send(data, window)
        with self.desk.db() as db:
            db.execute("BEGIN")
            _, eligible, more, fingerprint = self.desk.audience(db, data)
            scope, clauses, args = self.desk.audience_source(db, data)
            roster = self.list_contacts(db, scope, clauses, args)
            candidates = {row["id"]: dict(row, status="eligible", preview_only=False) for row in eligible[:5]}
            preview_niches = list(dict.fromkeys([*overrides, *(item["value"] for item in roster["niches"])]))[:50] if overrides else []
            for slug in preview_niches:
                current = next((contact for contact in candidates.values() if contact["niche_slug"] == slug), None)
                if current:
                    continue
                row = db.execute(f"""SELECT {CONTACT_COLUMNS} {AUDIENCE_CONTACTS}{segments.where(clauses)}
                                     AND COALESCE(pp.niche_slug,'')=? ORDER BY c.suppressed,{ELIGIBLE} DESC,c.id LIMIT 1""",
                                 (*args, slug)).fetchone()
                if row:
                    candidates[row["id"]] = dict(row, preview_only=True)
        candidates = list(candidates.values())
        chosen = next((row for row in candidates if row["id"] == data.get("sample_id")), None)
        if chosen is None:
            chosen = candidates[0] if candidates else {"name": "Jordan", "company": "Example Company"}
        slug = chosen.get("niche_slug")
        if slug in overrides:
            copy = overrides[slug]
            subject, body, steps, variant = copy["subject"], copy["body"], copy["steps"], None
        return {
            **roster, "count": len(eligible), "audience_key": fingerprint, "has_more": more,
            "ab_eligible": sum(row["niche_slug"] not in overrides for row in eligible),
            "samples": [{key: c[key] for key in ("id", "name", "company", "address", "prospect_name", "status", "preview_only")}
                        for c in candidates],
            "sample_id": chosen["id"] if candidates else None,
            "preview_niche": slug if slug in overrides else None,
            "messages": self.messages(channel, subject, body, steps, variant, chosen),
            "times": [first, *(due for due, _ in self.desk.followup_times(first, steps, window))],
            "sender_ready": self.connections()[channel]["ready"],
        }

    def test_send(self, data):
        channel = channel_of(data)
        self.desk.require_sender(channel)
        if data.get("confirm_test") is not True:
            raise Invalid("Confirm that you control the test destination.")
        request_id = field(data, "request_id", 80)
        address = address_for(channel, field(data, "destination", 254))
        subject, body, steps, variant = self.desk.campaign_content(data)
        overrides = self.desk.niche_sequences(data)
        niche = data.get("preview_niche")
        if isinstance(niche, str) and niche in overrides:
            copy = overrides[niche]
            subject, body, steps, variant = copy["subject"], copy["body"], copy["steps"], None
        step = number(data, "step", 0, len(steps))
        use_b = data.get("variant") == "B"
        if use_b and not variant:
            raise Invalid("Add variant B before sending a test.")
        if use_b:
            subject, body = variant["subject"], variant["body"]
        if step:
            subject, body = steps[step - 1].get("subject", subject), steps[step - 1]["body"]
        out = self.desk.render(None, {"name": "Jordan", "company": "Example Company", "channel": channel,
                                     "address": address, "kind": "test", "subject": "[Test] " + subject,
                                     "body": "[Test] " + body}, preview=True)
        fingerprint = hashlib.sha256(json.dumps([channel, address, subject, body]).encode()).hexdigest()
        with self.desk.db(True) as db:
            existing = db.execute("SELECT fingerprint,status,detail FROM campaign_tests WHERE request_id=?",
                                  (request_id,)).fetchone()
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise Invalid("The test changed. Start a new test.")
                return {"status": existing["status"], "detail": existing["detail"], "demo": not self.s.live}
            if db.execute("SELECT COUNT(*) FROM campaign_tests WHERE created>?", (now() - 60,)).fetchone()[0] >= 6:
                raise Invalid("Wait a minute before sending another test.")
            db.execute("INSERT INTO campaign_tests VALUES (?,?,?,'sending','')", (request_id, fingerprint, now()))
        try:
            self.desk.providers.send(out)
        except ProviderError as exc:
            status, detail = ("unknown" if exc.uncertain else "failed"), str(exc)
        else:
            status, detail = "accepted", "Test simulated in demo mode." if not self.s.live else "Accepted by the provider."
        with self.desk.db(True) as db:
            db.execute("UPDATE campaign_tests SET status=?,detail=? WHERE request_id=?", (status, detail, request_id))
        return {"status": status, "detail": detail, "demo": not self.s.live}

    def report(self, campaign_id, before=0):
        with self.desk.db() as db:
            db.execute("BEGIN")
            campaign = db.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
            if campaign is None:
                raise Invalid("Campaign was not found.")
            rows = db.execute(
                """SELECT variant,
                          COUNT(*) FILTER (WHERE kind='initial') AS recipients,
                          COUNT(*) FILTER (WHERE kind='initial' AND status='accepted') AS initial_accepted,
                          COUNT(*) FILTER (WHERE kind='initial' AND delivery='delivered') AS initial_delivered,
                          COUNT(*) FILTER (WHERE kind!='inbound' AND status='accepted') AS accepted,
                          COUNT(*) FILTER (WHERE delivery='delivered') AS delivered,
                          COUNT(*) FILTER (WHERE status IN ('failed','unknown') OR delivery IN ('failed','bounced')) AS issues,
                          COUNT(*) FILTER (WHERE status IN ('queued','sending')) AS queued,
                          COUNT(*) FILTER (WHERE status='skipped') AS skipped,
                          COUNT(DISTINCT CASE WHEN kind='inbound' AND status!='ignored'
                                AND unsubscribe=0 AND detail NOT IN ('Opted out','Contact opted out')
                                THEN contact_id END) AS replied,
                          COUNT(DISTINCT CASE WHEN unsubscribe=1 OR (kind='inbound' AND detail='Opted out')
                                THEN contact_id END) AS opted_out,
                          COUNT(DISTINCT CASE WHEN opened IS NOT NULL THEN contact_id END) AS opened,
                          COUNT(DISTINCT CASE WHEN clicked IS NOT NULL THEN contact_id END) AS clicked
                   FROM messages WHERE campaign_id=? GROUP BY variant ORDER BY variant""", (campaign_id,),
            ).fetchall()
            stages = db.execute(
                """SELECT step,COUNT(*) AS enrolled,
                          COUNT(*) FILTER (WHERE status='accepted') AS accepted,
                          COUNT(*) FILTER (WHERE delivery='delivered') AS delivered,
                          COUNT(*) FILTER (WHERE status IN ('queued','sending')) AS queued
                   FROM messages WHERE campaign_id=? AND kind IN ('initial','followup') GROUP BY step ORDER BY step""",
                (campaign_id,),
            ).fetchall()
            events = db.execute(
                """SELECT m.id,m.contact_id,m.kind,m.step,m.variant,m.status,m.delivery,m.delivery_detail,m.detail,m.due,m.updated,
                          c.name,c.address,COALESCE(p.company,'') AS company
                   FROM messages m JOIN contacts c ON c.id=m.contact_id
                   LEFT JOIN prospect_channels pc ON pc.contact_id=c.id LEFT JOIN prospects p ON p.id=pc.prospect_id
                   WHERE m.campaign_id=? AND (?=0 OR m.id<?) ORDER BY m.id DESC LIMIT 31""",
                (campaign_id, before, before),
            ).fetchall()
            overrides = {row["niche_slug"]: {"subject": row["subject"], "body": row["body"],
                                              "steps": json.loads(row["sequence_json"])}
                         for row in db.execute("SELECT * FROM campaign_niche_sequences WHERE campaign_id=?", (campaign_id,))}
            metrics = campaign_metrics.desk_metrics(db, [campaign_id]).get(campaign_id) or campaign_metrics.finalize({})
            by_variant = campaign_metrics.breakdown(db, "campaign", campaign_id)["variants"]
            tracking = campaign_metrics.tracking_flags(self.desk, db, campaign_id=campaign_id)
        audience = json.loads(campaign["audience_json"])
        sequence = json.loads(campaign["sequence_json"])
        if not sequence and campaign["followup"]:
            sequence = [{"hours": campaign["delay_hours"], "body": campaign["followup"]}]
        payload = {
            "name": campaign["name"], "channel": campaign["channel"], "subject": campaign["subject"],
            "body": campaign["body"], "steps": sequence, "starts": "",
            "variant_b": json.loads(campaign["variant_b_json"]) or None,
            "window": json.loads(campaign["window_json"]) or self.desk.campaign_window({}),
            "offer": json.loads(campaign["offer_json"]) or None, "confirm_proof": True,
            "auto_reply": bool(campaign["auto_reply"]), "auto_payment": bool(campaign["auto_payment"]),
            "list_id": audience.get("list_id", 0), "stage": audience.get("stage", ""),
            "recipient_limit": audience.get("recipient_limit", 1000), "after_contact_id": 0,
            "criteria": audience.get("criteria"), "segment_id": audience.get("segment_id", 0),
            "niche_sequences": overrides,
        }
        return {
            "id": campaign_id, "paused": bool(campaign["paused"]), "cancelled": bool(campaign["cancelled"]),
            "next_batch": campaign["next_batch"], "starts": campaign["starts"], "payload": payload,
            "list_name": audience.get("list_name") or audience.get("segment_name") or ("Prospect segment" if payload["criteria"] else ""),
            "stats": [{**dict(row), **{key: by_variant.get(row["variant"], {}).get(key, 0)
                                       for key in ("opened", "clicked")}} for row in rows],
            "steps": [dict(row) for row in stages], "activity": [dict(row) for row in events[:30]],
            "next": events[29]["id"] if len(events) > 30 else None,
            "metrics": metrics, "tracking": tracking,
        }

    def cancel(self, data):
        campaign_id = number(data, "campaign_id")
        with self.desk.db(True) as db:
            if not db.execute("UPDATE campaigns SET cancelled=1 WHERE id=?", (campaign_id,)).rowcount:
                raise Invalid("Campaign was not found.")
            db.execute("""UPDATE messages SET status='skipped',detail='Campaign cancelled',updated=?
                          WHERE campaign_id=? AND status='queued' AND kind!='manual'""", (now(), campaign_id))
            db.execute("""UPDATE messages SET status='review',detail='Campaign cancelled',updated=?
                          WHERE campaign_id=? AND status IN ('pending_ai','classifying')""", (now(), campaign_id))
