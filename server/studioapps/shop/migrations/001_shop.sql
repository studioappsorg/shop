-- Shop 0.1.0: settings, products, buying, delivery, codes and other apps.

CREATE TABLE settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,          -- JSON
    updated_at TEXT NOT NULL
);

CREATE TABLE idempotency_keys (
    api_key_id  TEXT NOT NULL,
    key         TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (api_key_id, key)
);

-- Who on the staff did what, and when.
CREATE TABLE audit_log (
    id          TEXT PRIMARY KEY,
    entity      TEXT NOT NULL,
    entity_id   TEXT NOT NULL,
    action      TEXT NOT NULL,
    changes     TEXT NOT NULL DEFAULT '{}',
    user_id     TEXT,
    user_name   TEXT NOT NULL DEFAULT '',
    at          TEXT NOT NULL
);
CREATE INDEX audit_by_entity ON audit_log (entity, entity_id, at);
CREATE INDEX audit_by_time ON audit_log (at);
-- Business settings shared with StudioHub (studioapps.settings' tables), and its events and actions.
CREATE TABLE shared_settings (
    section    TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT 'app' CHECK (source IN ('app', 'hub')),
    updated_at TEXT NOT NULL
);
CREATE TABLE shared_settings_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE hub_events (
    id              TEXT PRIMARY KEY,
    type            TEXT NOT NULL,
    occurred_at     TEXT NOT NULL,
    data            TEXT NOT NULL,
    link            TEXT NOT NULL DEFAULT '',
    caused_by       TEXT,
    automation      TEXT,
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL
);
CREATE TABLE hub_actions (
    key         TEXT PRIMARY KEY,
    action      TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    reply       TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX hub_actions_by_age ON hub_actions (created_at);
CREATE TABLE mail_queue (
    id              TEXT PRIMARY KEY,
    message         TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'sent', 'failed')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL,
    last_error      TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    sent_at         TEXT
);
CREATE INDEX mail_queue_due ON mail_queue (status, next_attempt_at);
CREATE TABLE throttle (key TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX throttle_by_key ON throttle (key, at);

-- ---------------------------------------------------------------- products

CREATE TABLE products (
    id             TEXT PRIMARY KEY,
    slug           TEXT NOT NULL UNIQUE,
    name           TEXT NOT NULL,
    summary        TEXT NOT NULL DEFAULT '',   -- a line or two, for cards
    description    TEXT NOT NULL DEFAULT '',   -- Markdown, as long as needed
    category       TEXT NOT NULL DEFAULT '',
    label          TEXT NOT NULL DEFAULT '',   -- "New"
    price          INTEGER NOT NULL DEFAULT 0, -- whole cents, tax included
    status         TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'live', 'sold_out', 'archived')),
    delivery       TEXT NOT NULL DEFAULT 'arranged' CHECK (delivery IN ('download', 'made', 'access', 'arranged')),
    delivery_note  TEXT NOT NULL DEFAULT '',   -- told to the buyer after they pay
    member_product TEXT NOT NULL DEFAULT '',   -- what it opens in Members
    join_url       TEXT NOT NULL DEFAULT '',   -- a membership bought in Members: Join, not Add to cart
    most           INTEGER NOT NULL DEFAULT 0, -- the most in one order; 0: no limit
    giftable       INTEGER NOT NULL DEFAULT 0,
    questions      TEXT NOT NULL DEFAULT '[]', -- JSON (questions.py)
    position       INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE TABLE pictures (
    id         TEXT PRIMARY KEY,
    width      INTEGER NOT NULL,
    height     INTEGER NOT NULL,
    widths     TEXT NOT NULL DEFAULT '[]',     -- JSON: the smaller copies kept
    created_at TEXT NOT NULL
);

CREATE TABLE product_pictures (
    product_id TEXT NOT NULL REFERENCES products (id) ON DELETE CASCADE,
    picture_id TEXT NOT NULL REFERENCES pictures (id),
    dark_id    TEXT REFERENCES pictures (id),
    alt        TEXT NOT NULL DEFAULT '',
    position   INTEGER NOT NULL,
    PRIMARY KEY (product_id, picture_id)
);

-- Information sections. A shared one is written once and used by many products.
CREATE TABLE shared_sections (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('text', 'table', 'files')),
    content    TEXT NOT NULL,                  -- JSON: {body} | {columns, rows, note} | {files}
    agree      INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE TABLE product_sections (
    product_id TEXT NOT NULL REFERENCES products (id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,
    shared_id  TEXT REFERENCES shared_sections (id) ON DELETE CASCADE,
    title      TEXT NOT NULL DEFAULT '',
    kind       TEXT NOT NULL DEFAULT 'text',
    content    TEXT NOT NULL DEFAULT '{}',
    agree      INTEGER NOT NULL DEFAULT 0,     -- the buyer has to agree to it
    PRIMARY KEY (product_id, position)
);

-- The owner's own starting sets: of sections, or of questions.
CREATE TABLE sets (
    id      TEXT PRIMARY KEY,
    kind    TEXT NOT NULL CHECK (kind IN ('sections', 'questions')),
    name    TEXT NOT NULL,
    content TEXT NOT NULL
);

-- ---------------------------------------------------------------- files

CREATE TABLE files (
    id           TEXT PRIMARY KEY,
    title        TEXT NOT NULL,
    filename     TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size         INTEGER NOT NULL,
    storage      TEXT NOT NULL,
    key          TEXT NOT NULL,
    ready        INTEGER NOT NULL DEFAULT 0,
    item_id      TEXT,                          -- made for one order: never in the list of files
    created_at   TEXT NOT NULL
);
CREATE INDEX files_by_item ON files (item_id);
CREATE TABLE product_files (
    product_id TEXT NOT NULL REFERENCES products (id) ON DELETE CASCADE,
    file_id    TEXT NOT NULL REFERENCES files (id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,
    PRIMARY KEY (product_id, file_id)
);

-- ---------------------------------------------------------------- buying

CREATE TABLE carts (
    id         TEXT PRIMARY KEY,                -- long and random: having it is what lets you see it
    site       TEXT NOT NULL DEFAULT '',        -- the connected website they came from
    email      TEXT NOT NULL DEFAULT '',
    name       TEXT NOT NULL DEFAULT '',
    code       TEXT NOT NULL DEFAULT '',
    order_id   TEXT,                            -- paid for: this cart is finished with
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE cart_items (
    id          TEXT PRIMARY KEY,
    cart_id     TEXT NOT NULL REFERENCES carts (id) ON DELETE CASCADE,
    product_id  TEXT NOT NULL REFERENCES products (id) ON DELETE CASCADE,
    quantity    INTEGER NOT NULL DEFAULT 1,
    seen_price  INTEGER NOT NULL,               -- when it was added, to say if it's changed
    gift        TEXT NOT NULL DEFAULT '',       -- JSON {to, message}, when it's a present
    answers     TEXT NOT NULL DEFAULT '',       -- sealed
    answered_at TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX cart_items_by_cart ON cart_items (cart_id);

CREATE TABLE orders (
    id           TEXT PRIMARY KEY,
    number       INTEGER UNIQUE,                -- given when it's paid
    cart_id      TEXT NOT NULL DEFAULT '',
    site         TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'started'
                 CHECK (status IN ('started', 'pending', 'paid', 'completed', 'refunded', 'disputed', 'failed')),
    email        TEXT NOT NULL,
    name         TEXT NOT NULL DEFAULT '',
    subtotal     INTEGER NOT NULL,
    discount     INTEGER NOT NULL DEFAULT 0,
    total        INTEGER NOT NULL,
    tax          INTEGER NOT NULL DEFAULT 0,    -- the part of the total that's tax
    tax_name     TEXT NOT NULL DEFAULT '',
    currency     TEXT NOT NULL,
    code         TEXT NOT NULL DEFAULT '',
    provider     TEXT NOT NULL DEFAULT '' CHECK (provider IN ('', 'stripe', 'paypal', 'free')),
    provider_ref TEXT NOT NULL DEFAULT '',      -- Stripe's Checkout session, or PayPal's order
    payment      TEXT NOT NULL DEFAULT '',      -- the payment itself, for refunds
    refunded     INTEGER NOT NULL DEFAULT 0,
    test         INTEGER NOT NULL DEFAULT 0,
    invoice_url  TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    paid_at      TEXT,
    completed_at TEXT
);
CREATE INDEX orders_by_time ON orders (created_at);
CREATE INDEX orders_by_ref ON orders (provider_ref);
CREATE INDEX orders_by_payment ON orders (payment);

CREATE TABLE order_items (
    id             TEXT PRIMARY KEY,
    order_id       TEXT NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    product_id     TEXT NOT NULL,
    slug           TEXT NOT NULL,
    name           TEXT NOT NULL,
    price          INTEGER NOT NULL,            -- each, before any discount
    quantity       INTEGER NOT NULL,
    paid           INTEGER NOT NULL,            -- for the line, after the discount
    delivery       TEXT NOT NULL,
    delivery_note  TEXT NOT NULL DEFAULT '',
    member_product TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'waiting'
                   CHECK (status IN ('waiting', 'making', 'ready', 'delivered', 'refunded')),
    trouble        TEXT NOT NULL DEFAULT '',    -- whoever's making it says it went wrong
    gift           TEXT NOT NULL DEFAULT '',
    answers        TEXT NOT NULL DEFAULT '',    -- sealed
    questions      TEXT NOT NULL DEFAULT '[]',  -- as they were asked
    check_place    INTEGER NOT NULL DEFAULT 0,  -- a town that wasn't found
    answers_gone   TEXT,
    ready_at       TEXT,
    delivered_at   TEXT
);
CREATE INDEX order_items_by_order ON order_items (order_id);
CREATE INDEX order_items_by_status ON order_items (status);

-- The exact words a buyer agreed to.
CREATE TABLE agreements (
    order_id  TEXT NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    title     TEXT NOT NULL,
    body      TEXT NOT NULL,
    agreed_at TEXT NOT NULL
);

-- What happened to an order, for its History.
CREATE TABLE order_events (
    id       TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    words    TEXT NOT NULL,
    by_name  TEXT NOT NULL DEFAULT '',
    at       TEXT NOT NULL
);
CREATE INDEX order_events_by_order ON order_events (order_id, id);

-- A buyer's private link to their order.
CREATE TABLE order_links (
    token_hash TEXT PRIMARY KEY,
    order_id   TEXT NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);

-- ---------------------------------------------------------------- codes

CREATE TABLE discounts (
    id         TEXT PRIMARY KEY,
    code       TEXT NOT NULL UNIQUE,            -- upper case
    kind       TEXT NOT NULL CHECK (kind IN ('percent', 'amount')),
    value      INTEGER NOT NULL,                -- whole percent, or cents
    products   TEXT NOT NULL DEFAULT '[]',      -- JSON ids; none means all
    starts_on  TEXT,
    ends_on    TEXT,
    max_uses   INTEGER NOT NULL DEFAULT 0,      -- 0: no limit
    active     INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE gift_codes (
    id            TEXT PRIMARY KEY,
    code          TEXT NOT NULL UNIQUE,
    product_id    TEXT NOT NULL REFERENCES products (id),
    source        TEXT NOT NULL CHECK (source IN ('gift', 'owner', 'test')),
    from_item     TEXT,                         -- the order item that bought it
    recipient     TEXT NOT NULL DEFAULT '',
    message       TEXT NOT NULL DEFAULT '',
    note          TEXT NOT NULL DEFAULT '',
    expires_on    TEXT NOT NULL,
    used_order    TEXT,
    cancelled_at  TEXT,
    created_at    TEXT NOT NULL
);
CREATE INDEX gift_codes_by_item ON gift_codes (from_item);

-- ---------------------------------------------------------------- other apps

-- What a payment service or webhook has told us already.
CREATE TABLE heard (id TEXT PRIMARY KEY, at TEXT NOT NULL);

CREATE TABLE sites (
    id          TEXT PRIMARY KEY,
    origin      TEXT NOT NULL UNIQUE,           -- https://example.com
    name        TEXT NOT NULL DEFAULT '',
    look        TEXT NOT NULL DEFAULT '{}',     -- JSON {css, before, after, attrs}: the site's own design
    hook_url    TEXT NOT NULL DEFAULT '',
    hook_secret TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE webhooks (
    id         TEXT PRIMARY KEY,
    app        TEXT NOT NULL DEFAULT '' CHECK (app IN ('', 'ledger', 'reports', 'inbox', 'members')),
    url        TEXT NOT NULL,
    events     TEXT NOT NULL,                   -- JSON list; ["*"] for all
    answers    INTEGER NOT NULL DEFAULT 0,      -- item.ordered carries the buyer's answers
    secret     TEXT NOT NULL,
    active     INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE outgoing (
    id              TEXT PRIMARY KEY,
    webhook_id      TEXT REFERENCES webhooks (id) ON DELETE CASCADE,
    site_id         TEXT REFERENCES sites (id) ON DELETE CASCADE,
    event           TEXT NOT NULL,
    payload         TEXT NOT NULL,
    about           TEXT NOT NULL DEFAULT '',   -- the product, order or item it's about
    status          TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'sent', 'failed', 'skipped')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT NOT NULL DEFAULT '',
    next_attempt_at TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE INDEX outgoing_due ON outgoing (status, next_attempt_at);
CREATE INDEX outgoing_about ON outgoing (about);
