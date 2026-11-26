-- Common one-pass press setup shared by every representative in a binder.
ALTER TABLE binder_entries ADD COLUMN IF NOT EXISTS locked BOOLEAN NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS binder_setups (
    binder_code VARCHAR(20) PRIMARY KEY REFERENCES binders(code),
    paper VARCHAR(20) CHECK (paper IN ('cotton', 'rag')),
    depth_low_um DOUBLE PRECISION NOT NULL,
    depth_high_um DOUBLE PRECISION NOT NULL,
    lateral_low_mm DOUBLE PRECISION NOT NULL,
    lateral_high_mm DOUBLE PRECISION NOT NULL,
    pin_low_mm DOUBLE PRECISION NOT NULL,
    pin_high_mm DOUBLE PRECISION NOT NULL,
    overlap_volume DOUBLE PRECISION NOT NULL CHECK (overlap_volume >= 0),
    plan_token VARCHAR(128) NOT NULL,
    source_digest VARCHAR(64) NOT NULL,
    plan_json TEXT,
    confirmed_by VARCHAR(120),
    confirmed_at TIMESTAMPTZ,
    CHECK (depth_high_um > depth_low_um),
    CHECK (lateral_high_mm > lateral_low_mm),
    CHECK (pin_high_mm > pin_low_mm)
);

CREATE INDEX IF NOT EXISTS idx_binder_entries_plate ON binder_entries(binder_code, plate_code);
