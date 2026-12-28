CREATE TABLE `fundamentals_cache` (
	`symbol` text PRIMARY KEY NOT NULL,
	`cik` integer,
	`payload_json` text NOT NULL,
	`fetched_at` integer NOT NULL
);
