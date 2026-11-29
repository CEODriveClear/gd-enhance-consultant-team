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
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS message_queue ON messages(status, due, id);
CREATE INDEX IF NOT EXISTS message_thread ON messages(contact_id, id DESC);
CREATE INDEX IF NOT EXISTS message_provider ON messages(provider_id);
CREATE UNIQUE INDEX IF NOT EXISTS one_automated_reply
    ON messages(replied_to) WHERE kind = 'auto_reply';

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
