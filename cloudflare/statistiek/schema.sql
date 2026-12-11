-- Database van de statistiek van PTZ Control (Cloudflare D1 = SQLite).
-- Aanmaken: npx wrangler d1 execute ptz-statistiek --remote --file=schema.sql

-- één regel per installatie per dag (dagelijks seintje)
CREATE TABLE IF NOT EXISTS pings (
  id TEXT NOT NULL,            -- willekeurig installatie-ID
  dag TEXT NOT NULL,           -- JJJJ-MM-DD (UTC)
  versie TEXT, os TEXT, soort TEXT,
  minuten INTEGER DEFAULT 0,   -- minuten dat de app aanstond sinds het vorige seintje
  volg_minuten REAL DEFAULT 0,
  presets INTEGER DEFAULT 0,
  cameras INTEGER,
  data TEXT,                   -- het hele seintje (JSON)
  PRIMARY KEY (id, dag)
);

-- één regel per keer volgen (per camera)
CREATE TABLE IF NOT EXISTS sessies (
  sid TEXT PRIMARY KEY,        -- installatie-ID + sessie-ID
  id TEXT NOT NULL,
  sessie TEXT,
  start INTEGER,               -- Unix-tijd
  versie TEXT, camera TEXT,
  gemeten_s REAL, buiten_pct REAL, kwijt_pct REAL, afwijking REAL, omk_min REAL,
  wissels INTEGER, fps REAL, beeldhoek REAL, gain REAL, vertraging REAL,
  oefenstand INTEGER DEFAULT 0,
  data TEXT                    -- de hele samenvatting (JSON)
);
CREATE INDEX IF NOT EXISTS sessies_start ON sessies(start);

-- meetlog-bestanden in R2
CREATE TABLE IF NOT EXISTS meetlogs (
  key TEXT PRIMARY KEY,
  id TEXT NOT NULL,
  ontvangen INTEGER,
  versie TEXT,
  bytes INTEGER, regels INTEGER,
  van REAL, tot REAL           -- eerste/laatste tijd in het bestand (Unix-tijd)
);
CREATE INDEX IF NOT EXISTS meetlogs_ontvangen ON meetlogs(ontvangen);

-- grenzen per installatie per dag (tegen misbruik van het token), zie README
CREATE TABLE IF NOT EXISTS quota (
  id TEXT NOT NULL,            -- installatie-ID, of '*' voor geweigerde verzoeken
  dag TEXT NOT NULL,
  soort TEXT NOT NULL,         -- ping | sessie | meetlog | geweigerd
  n INTEGER DEFAULT 0,
  bytes INTEGER DEFAULT 0,
  PRIMARY KEY (id, dag, soort)
);
-- wanneer een installatie voor het eerst iets stuurde (max. nieuwe installaties per dag)
CREATE TABLE IF NOT EXISTS installaties (
  id TEXT PRIMARY KEY,
  eerst TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS installaties_eerst ON installaties(eerst);
