PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY,
    channel TEXT NOT NULL CHECK (channel IN ('sms','email')),
    address TEXT NOT NULL,
    name TEXT NOT NULL,
    opted_in INTEGER NOT NULL,
    consent_source TEXT NOT NULL,
    consent_at TEXT NOT NULL,
    suppressed INTEGER NOT NULL DEFAULT 0,
    lead_status TEXT NOT NULL DEFAULT 'lead',
    lead_status_source TEXT NOT NULL DEFAULT '',
    lead_status_reason TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    UNIQUE(channel,address)
);
CREATE TABLE IF NOT EXISTS campaigns (
    id INTEGER PRIMARY KEY,
    request_id TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    channel TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    followup TEXT NOT NULL,
    delay_hours INTEGER NOT NULL,
    auto_reply INTEGER NOT NULL,
    auto_payment INTEGER NOT NULL,
    created INTEGER NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0,
    offer_json TEXT NOT NULL DEFAULT '{}',
    sequence_json TEXT NOT NULL DEFAULT '[]',
    starts INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    contact_id INTEGER NOT NULL REFERENCES contacts(id),
    campaign_id INTEGER REFERENCES campaigns(id),
    kind TEXT NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    status TEXT NOT NULL,
    due INTEGER NOT NULL,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    provider_id TEXT,
    rendered TEXT,
    source_id TEXT UNIQUE,
    opened INTEGER,
    replied_to INTEGER REFERENCES messages(id),
    step INTEGER NOT NULL DEFAULT 0,
    niche_slug TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    email_message_id TEXT NOT NULL DEFAULT '',
    body_html TEXT NOT NULL DEFAULT '',
    bulk_run_id INTEGER
);
CREATE INDEX IF NOT EXISTS message_queue ON messages(status, due, id);
CREATE INDEX IF NOT EXISTS message_thread ON messages(contact_id, id DESC);
CREATE INDEX IF NOT EXISTS message_provider ON messages(provider_id);
CREATE INDEX IF NOT EXISTS message_campaign ON messages(campaign_id, contact_id, id);
CREATE INDEX IF NOT EXISTS message_bulk_run ON messages(bulk_run_id, contact_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS one_automated_reply
    ON messages(replied_to) WHERE kind = 'auto_reply';

CREATE TABLE IF NOT EXISTS campaign_drafts (
    id INTEGER PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    payload TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    updated INTEGER NOT NULL,
    campaign_id INTEGER REFERENCES campaigns(id)
);
CREATE TABLE IF NOT EXISTS campaign_niche_sequences (
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
    niche_slug TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    sequence_json TEXT NOT NULL,
    PRIMARY KEY (campaign_id, niche_slug)
);
CREATE TABLE IF NOT EXISTS campaign_tests (
    request_id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    created INTEGER NOT NULL,
    status TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS slots (
    id INTEGER PRIMARY KEY,
    starts INTEGER UNIQUE NOT NULL,
    contact_id INTEGER REFERENCES contacts(id),
    campaign_id INTEGER REFERENCES campaigns(id),
    booked INTEGER
);
CREATE TABLE IF NOT EXISTS links (
    token TEXT PRIMARY KEY,
    contact_id INTEGER NOT NULL REFERENCES contacts(id),
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
    kind TEXT NOT NULL,
    UNIQUE(contact_id,campaign_id,kind)
);
CREATE TABLE IF NOT EXISTS payments (
    session_id TEXT PRIMARY KEY,
    token TEXT NOT NULL REFERENCES links(token),
    amount INTEGER NOT NULL,
    currency TEXT NOT NULL,
    created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS open_events (
    provider_id TEXT PRIMARY KEY,
    opened INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS lists (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS list_members (
    list_id INTEGER NOT NULL REFERENCES lists(id),
    contact_id INTEGER NOT NULL REFERENCES contacts(id),
    PRIMARY KEY(list_id,contact_id)
);
CREATE TABLE IF NOT EXISTS imports (
    id TEXT PRIMARY KEY,
    list_name TEXT NOT NULL COLLATE NOCASE,
    status TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    records INTEGER NOT NULL DEFAULT 0,
    contact_channels INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    errors TEXT NOT NULL DEFAULT '[]',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS import_queue ON imports(status,created);
CREATE INDEX IF NOT EXISTS imports_by_list ON imports(list_name,status);

CREATE INDEX IF NOT EXISTS list_members_contact ON list_members(contact_id, list_id);
CREATE INDEX IF NOT EXISTS slot_contact_booked ON slots(contact_id) WHERE booked IS NOT NULL;

CREATE TABLE IF NOT EXISTS prospects (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    company TEXT NOT NULL DEFAULT '',
    stage TEXT CHECK(stage IN ('new','attempted','engaged','qualified','booked','won','lost')),
    created INTEGER NOT NULL,
    deal_value_cents INTEGER NOT NULL DEFAULT 0,
    deal_probability INTEGER NOT NULL DEFAULT 0,
    expected_close TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS prospect_channels (
    contact_id INTEGER PRIMARY KEY REFERENCES contacts(id),
    prospect_id INTEGER NOT NULL REFERENCES prospects(id)
);
CREATE INDEX IF NOT EXISTS prospect_channels_owner ON prospect_channels(prospect_id, contact_id);
CREATE TABLE IF NOT EXISTS prospect_events (
    id INTEGER PRIMARY KEY,
    prospect_id INTEGER NOT NULL REFERENCES prospects(id),
    kind TEXT NOT NULL CHECK(kind IN ('call','stage')),
    value TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL,
    request_id TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS prospect_events_recent ON prospect_events(prospect_id, kind, created DESC, id DESC);

CREATE TABLE IF NOT EXISTS prospect_profiles (
    prospect_id INTEGER PRIMARY KEY REFERENCES prospects(id),
    niche TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    region TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    website TEXT NOT NULL DEFAULT '',
    linkedin TEXT NOT NULL DEFAULT '',
    email_verification TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    outreach_status TEXT NOT NULL DEFAULT '',
    owner TEXT NOT NULL DEFAULT '',
    niche_slug TEXT NOT NULL DEFAULT '',
    sub_niche TEXT NOT NULL DEFAULT '',
    headcount TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    filters_json TEXT NOT NULL,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS saved_views (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    settings TEXT NOT NULL,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS prospect_lists (
    prospect_id INTEGER NOT NULL REFERENCES prospects(id),
    list_id INTEGER NOT NULL REFERENCES lists(id),
    PRIMARY KEY (prospect_id, list_id)
);
CREATE INDEX IF NOT EXISTS prospect_lists_by_list ON prospect_lists(list_id, prospect_id);
CREATE TABLE IF NOT EXISTS prospect_business_keys (
    identity TEXT PRIMARY KEY,
    prospect_id INTEGER NOT NULL REFERENCES prospects(id)
);
CREATE TABLE IF NOT EXISTS lead_runs (
    id INTEGER PRIMARY KEY,
    request TEXT NOT NULL,
    status TEXT NOT NULL,
    cursor INTEGER NOT NULL DEFAULT 0,
    partial INTEGER NOT NULL DEFAULT 0,
    detail TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS lead_runs_queue ON lead_runs(status, id);
CREATE TABLE IF NOT EXISTS lead_results (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES lead_runs(id),
    provider_id TEXT NOT NULL,
    identity TEXT NOT NULL,
    business TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    email_status TEXT NOT NULL DEFAULT 'unavailable',
    email_source TEXT NOT NULL DEFAULT '',
    email_source_url TEXT NOT NULL DEFAULT '',
    UNIQUE(run_id, provider_id),
    UNIQUE(run_id, identity)
);
CREATE TABLE IF NOT EXISTS lead_enrichments (
    result_id INTEGER PRIMARY KEY REFERENCES lead_results(id),
    status TEXT NOT NULL,
    phase TEXT NOT NULL,
    use_hunter INTEGER NOT NULL,
    verify INTEGER NOT NULL,
    department TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    updated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS lead_enrichments_queue ON lead_enrichments(status, result_id);

CREATE TABLE IF NOT EXISTS mission_goal (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    target_cents INTEGER NOT NULL,
    start_date TEXT NOT NULL,
    day_count INTEGER NOT NULL,
    revenue_mode TEXT NOT NULL CHECK (revenue_mode IN ('auto','manual')),
    manual_cents INTEGER
);

CREATE TABLE IF NOT EXISTS lead_import_jobs (
    id TEXT PRIMARY KEY,
    request_key TEXT NOT NULL UNIQUE,
    mode TEXT NOT NULL CHECK (mode IN ('mock','instantly')),
    request_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued','starting','running','complete','failed','review')),
    reserved_units INTEGER NOT NULL DEFAULT 0 CHECK (reserved_units >= 0),
    charged_units INTEGER NOT NULL DEFAULT 0 CHECK (charged_units >= 0),
    provider_json TEXT,
    list_id INTEGER REFERENCES lists(id),
    draft_id INTEGER REFERENCES campaign_drafts(id),
    progress INTEGER NOT NULL DEFAULT 0,
    saved INTEGER NOT NULL DEFAULT 0,
    checked INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL,
    next_check INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS lead_import_jobs_due ON lead_import_jobs(mode, status, next_check, created);

CREATE TABLE IF NOT EXISTS credit_ledger (
    id INTEGER PRIMARY KEY,
    job_id TEXT REFERENCES lead_import_jobs(id),
    kind TEXT NOT NULL CHECK (kind IN ('top_up','reserve','charge','release')),
    units INTEGER NOT NULL,
    balance_after INTEGER NOT NULL CHECK (balance_after >= 0),
    created INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS leadfinder_owned (
    mode TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    prospect_id INTEGER NOT NULL REFERENCES prospects(id),
    provider_results TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY(mode, provider_id)
);
CREATE INDEX IF NOT EXISTS leadfinder_owned_prospect ON leadfinder_owned(prospect_id);


CREATE TABLE IF NOT EXISTS leadfinder_saved_searches (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    state TEXT NOT NULL,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS leadfinder_recent_searches (
    state TEXT PRIMARY KEY,
    updated INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS leadfinder_waterfall (
    workspace INTEGER PRIMARY KEY CHECK (workspace=1),
    steps TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS leadfinder_enrich_runs (
    id INTEGER PRIMARY KEY,
    list_id INTEGER NOT NULL REFERENCES lists(id),
    kind TEXT NOT NULL,
    column_key TEXT NOT NULL,
    request TEXT NOT NULL,
    auto_update INTEGER NOT NULL DEFAULT 0,
    processed INTEGER NOT NULL DEFAULT 0,
    charged_units INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS leadfinder_enrich_automatic ON leadfinder_enrich_runs(list_id)
    WHERE auto_update=1;

CREATE TABLE IF NOT EXISTS leadfinder_enrich_results (
    list_id INTEGER NOT NULL,
    prospect_id INTEGER NOT NULL REFERENCES prospects(id),
    column_key TEXT NOT NULL,
    value TEXT NOT NULL,
    run_id INTEGER REFERENCES leadfinder_enrich_runs(id),
    PRIMARY KEY(list_id,prospect_id,column_key),
    FOREIGN KEY(prospect_id,list_id) REFERENCES prospect_lists(prospect_id,list_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS leadfinder_enrich_pending (
    run_id INTEGER NOT NULL REFERENCES leadfinder_enrich_runs(id),
    prospect_id INTEGER NOT NULL REFERENCES prospects(id),
    PRIMARY KEY(run_id,prospect_id)
);

CREATE TRIGGER IF NOT EXISTS leadfinder_auto_enrich_new_members
AFTER INSERT ON prospect_lists
BEGIN
    INSERT OR IGNORE INTO leadfinder_enrich_pending(run_id,prospect_id)
        SELECT id, NEW.prospect_id FROM leadfinder_enrich_runs
        WHERE list_id=NEW.list_id AND auto_update=1;
END;

CREATE TABLE IF NOT EXISTS leadfinder_suppression (
    digest TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS leadfinder_created_prospects (
    prospect_id INTEGER PRIMARY KEY REFERENCES prospects(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS leadfinder_created_contacts (
    contact_id INTEGER PRIMARY KEY REFERENCES contacts(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS leadfinder_audit (
    id INTEGER PRIMARY KEY,
    event TEXT NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS leadfinder_metrics (
    mode TEXT NOT NULL,
    metric TEXT NOT NULL,
    value INTEGER NOT NULL,
    PRIMARY KEY(mode,metric)
);

CREATE TABLE IF NOT EXISTS leadfinder_profile_details (
    mode TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    details TEXT NOT NULL,
    PRIMARY KEY(mode,provider_id),
    FOREIGN KEY(mode,provider_id) REFERENCES leadfinder_owned(mode,provider_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bulk_runs (
    id INTEGER PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    audience TEXT NOT NULL,
    messages TEXT NOT NULL,
    variant_b TEXT NOT NULL DEFAULT '{}',
    sender_domain TEXT NOT NULL DEFAULT '',
    from_email TEXT NOT NULL DEFAULT '',
    from_name TEXT NOT NULL DEFAULT '',
    reply_to TEXT NOT NULL DEFAULT '',
    window_json TEXT NOT NULL DEFAULT '{}',
    starts INTEGER NOT NULL,
    created INTEGER NOT NULL,
    eligible INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'scheduled',
    finished INTEGER NOT NULL DEFAULT 0,
    accepted INTEGER NOT NULL DEFAULT 0,
    delivered INTEGER NOT NULL DEFAULT 0,
    issues INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS bulk_members (
    run_id INTEGER NOT NULL REFERENCES bulk_runs(id),
    contact_id INTEGER NOT NULL REFERENCES contacts(id),
    batch INTEGER NOT NULL,
    due INTEGER NOT NULL,
    step INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'queued',
    tries INTEGER NOT NULL DEFAULT 0,
    variant TEXT NOT NULL DEFAULT 'A',
    PRIMARY KEY(run_id,contact_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS bulk_member_queue ON bulk_members(run_id,due,batch,contact_id) WHERE state='queued';
CREATE INDEX IF NOT EXISTS bulk_member_batch ON bulk_members(run_id,batch);
CREATE TABLE IF NOT EXISTS bulk_attempts (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES bulk_runs(id),
    contact_id INTEGER NOT NULL REFERENCES contacts(id),
    step INTEGER NOT NULL,
    tried INTEGER NOT NULL,
    status TEXT NOT NULL,
    provider_id TEXT,
    delivery TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    variant TEXT NOT NULL DEFAULT 'A'
);
CREATE UNIQUE INDEX IF NOT EXISTS bulk_provider_id ON bulk_attempts(provider_id) WHERE provider_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS bulk_attempt_leases ON bulk_attempts(tried) WHERE status='sending';
CREATE INDEX IF NOT EXISTS bulk_attempt_activity ON bulk_attempts(run_id,id DESC);
CREATE TABLE IF NOT EXISTS bulk_send_budget (
    minute INTEGER PRIMARY KEY,
    used INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS bulk_state (
    id INTEGER PRIMARY KEY CHECK(id=1),
    next_send_ms INTEGER NOT NULL DEFAULT 0,
    unsubscribe_key TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bulk_domains (
    id INTEGER PRIMARY KEY,
    domain TEXT NOT NULL COLLATE NOCASE UNIQUE,
    from_name TEXT NOT NULL DEFAULT '',
    from_email TEXT NOT NULL,
    reply_to TEXT NOT NULL DEFAULT '',
    mail_from TEXT NOT NULL DEFAULT '',
    daily_cap INTEGER NOT NULL DEFAULT 100,
    status TEXT NOT NULL DEFAULT 'pending',
    dkim_tokens TEXT NOT NULL DEFAULT '[]',
    checks_json TEXT NOT NULL DEFAULT '{}',
    detail TEXT NOT NULL DEFAULT '',
    is_default INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS mailbox_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    email TEXT NOT NULL DEFAULT '',
    from_name TEXT NOT NULL DEFAULT '',
    smtp_host TEXT NOT NULL DEFAULT 'mail.privateemail.com',
    smtp_port INTEGER NOT NULL DEFAULT 465,
    imap_host TEXT NOT NULL DEFAULT 'mail.privateemail.com',
    imap_port INTEGER NOT NULL DEFAULT 993,
    username TEXT NOT NULL DEFAULT '',
    password TEXT NOT NULL DEFAULT '',
    daily_cap INTEGER NOT NULL DEFAULT 100,
    enabled INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mailbox_sync (
    account TEXT PRIMARY KEY,
    uidvalidity INTEGER NOT NULL DEFAULT 0,
    last_uid INTEGER NOT NULL DEFAULT 0,
    last_sync INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    synced_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS signature_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name TEXT NOT NULL DEFAULT 'Mark Saffa',
    title TEXT NOT NULL DEFAULT 'Co-Founder, GD Enhance',
    phone TEXT NOT NULL DEFAULT '918.779.8971',
    extra_line TEXT NOT NULL DEFAULT '',
    mailing_address TEXT NOT NULL DEFAULT '',
    banner_alt TEXT NOT NULL DEFAULT 'GD Enhance — 5 billion YouTube views, 20 million Instagram and Facebook views, and 60,000+ leads generated',
    banner_mime TEXT NOT NULL DEFAULT '',
    banner_data BLOB,
    include_banner INTEGER NOT NULL DEFAULT 1,
    include_in_inbox INTEGER NOT NULL DEFAULT 1,
    include_in_campaigns INTEGER NOT NULL DEFAULT 1,
    updated INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS voice_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    provider TEXT NOT NULL DEFAULT 'cloudtalk',
    account_sid TEXT NOT NULL DEFAULT '',
    auth_token TEXT NOT NULL DEFAULT '',
    from_number TEXT NOT NULL DEFAULT '',
    agent_phone TEXT NOT NULL DEFAULT '',
    ct_key_id TEXT NOT NULL DEFAULT '',
    ct_key_secret TEXT NOT NULL DEFAULT '',
    ct_agent_id TEXT NOT NULL DEFAULT '',
    ct_agent_name TEXT NOT NULL DEFAULT '',
    record_calls INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY,
    contact_id INTEGER REFERENCES contacts(id),
    direction TEXT NOT NULL CHECK (direction IN ('outbound','inbound')),
    from_number TEXT NOT NULL DEFAULT '',
    to_number TEXT NOT NULL DEFAULT '',
    contact_name TEXT NOT NULL DEFAULT '',
    provider_sid TEXT UNIQUE,
    mode TEXT NOT NULL DEFAULT 'twilio',
    status TEXT NOT NULL DEFAULT 'initiated',
    outcome TEXT NOT NULL DEFAULT '',
    duration_sec INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    recording_url TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS calls_recent ON calls(created DESC, id DESC);
CREATE INDEX IF NOT EXISTS calls_contact ON calls(contact_id, id DESC);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL DEFAULT 0,
    username TEXT NOT NULL DEFAULT 'admin',
    role TEXT NOT NULL DEFAULT 'admin',
    name TEXT NOT NULL DEFAULT 'Admin',
    expires INTEGER NOT NULL,
    created INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_expires ON sessions(expires);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'rep' CHECK (role IN ('admin','rep')),
    password_hash TEXT NOT NULL,
    ct_agent_id TEXT NOT NULL DEFAULT '',
    signature_json TEXT NOT NULL DEFAULT '{}',
    active INTEGER NOT NULL DEFAULT 1,
    created INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    prospect_id INTEGER REFERENCES prospects(id) ON DELETE CASCADE,
    contact_id INTEGER REFERENCES contacts(id) ON DELETE SET NULL,
    assigned_to TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'followup' CHECK (kind IN ('call','email','meeting','followup')),
    title TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    due_at INTEGER NOT NULL,
    completed_at INTEGER,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS tasks_due ON tasks(completed_at, due_at, id);
CREATE INDEX IF NOT EXISTS tasks_prospect ON tasks(prospect_id, completed_at, due_at);

CREATE TABLE IF NOT EXISTS mailboxes (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    from_name TEXT NOT NULL DEFAULT '',
    smtp_host TEXT NOT NULL DEFAULT 'mail.privateemail.com',
    smtp_port INTEGER NOT NULL DEFAULT 465,
    imap_host TEXT NOT NULL DEFAULT 'mail.privateemail.com',
    imap_port INTEGER NOT NULL DEFAULT 993,
    username TEXT NOT NULL DEFAULT '',
    password TEXT NOT NULL DEFAULT '',
    daily_cap INTEGER NOT NULL DEFAULT 100,
    warmup_enabled INTEGER NOT NULL DEFAULT 0,
    warmup_start_date TEXT NOT NULL DEFAULT '',
    warmup_increment INTEGER NOT NULL DEFAULT 5,
    sent_today INTEGER NOT NULL DEFAULT 0,
    sent_day TEXT NOT NULL DEFAULT '',
    dns_json TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    is_primary INTEGER NOT NULL DEFAULT 0,
    last_used INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS availability_rules (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    days_json TEXT NOT NULL DEFAULT '[0,1,2,3,4]',
    start_hour INTEGER NOT NULL DEFAULT 9,
    end_hour INTEGER NOT NULL DEFAULT 17,
    duration_min INTEGER NOT NULL DEFAULT 30,
    buffer_min INTEGER NOT NULL DEFAULT 15,
    days_ahead INTEGER NOT NULL DEFAULT 14,
    timezone TEXT NOT NULL DEFAULT 'America/Chicago',
    external_url TEXT NOT NULL DEFAULT '',
    updated INTEGER NOT NULL DEFAULT 0
);
