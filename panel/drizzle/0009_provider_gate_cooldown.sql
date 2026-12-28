CREATE TABLE provider_gate (
  provider TEXT PRIMARY KEY,
  cooldown_until INTEGER NOT NULL,
  strikes INTEGER NOT NULL DEFAULT 0
);
