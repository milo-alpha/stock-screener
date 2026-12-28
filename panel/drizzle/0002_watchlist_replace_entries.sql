CREATE TABLE watchlist (
  symbol TEXT PRIMARY KEY,
  created_at INTEGER NOT NULL
);
--> statement-breakpoint
DROP TABLE entry_details;
--> statement-breakpoint
DROP TABLE entries;
