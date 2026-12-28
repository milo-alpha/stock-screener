CREATE TABLE `live_snapshot` (
	`id` integer PRIMARY KEY NOT NULL,
	`cnn_json` text,
	`indices_json` text,
	`refreshed_at` integer NOT NULL
);
