// Shapes of /api/web/* (node/compassnode/views.py; docs/protocol.md, 网页).

export type Card = [name: string, tier: number];
export type Places = number[]; // games by final place 1..8 (a hero's: shares of a place not known)
export type Interval = [number, number];

export interface Tribe {
	key: string;
	zh: string;
}

export interface Totals {
	games: number;
	guides: number;
	peers: number;
}

export interface Site {
	name: string;
	licenses: string[];
}

export interface Zip {
	file: string;
	size: number;
}

/** The overlay release this site mirrors (/release/latest.json). */
export interface Release {
	version: string;
	windows: Zip;
	mac: Zip;
}

export interface Hero {
	id: string;
	name: string;
	games: number;
	avg_place: number;
	interval: Interval;
	top4: number;
	first: number;
	pick_rate: number | null;
	offered: number;
	places: Places;
}

export interface Heroes {
	builds: string[];
	games: number;
	heroes: Hero[];
}

export interface Rating {
	tier: string | null;
	games: number;
	n_eff: number;
	delta: number;
}

// "active", or "retired" with a reason (taverncompass.ratings.REASONS).
export type Status = 'active' | 'retired';

export interface GuideRating extends Rating {
	status: Status;
	reason: string;
	gone: string[];
}

export interface GuideSummary extends GuideRating {
	id: string;
	name: string;
	author: string;
	key: string;
	day: string;
	season: string;
	tribes: Tribe[];
	core: Card[];
	likes: number;
	versions: number;
	why: string;
	places: Places;
}

// In a list: also its place in the order they came in, and its supporting cards (names to search).
export type GuideRow = GuideSummary & { seq: number; extra: Card[] };

export interface GuideList {
	guides: GuideRow[]; // the best first
}

// A landmark turn's row: mean and interval only when players took the guide up then.
export type TurnRow = { turn: number; games: number; n_eff: number } & (
	{ mean: number; interval: Interval } | { mean: null; interval: null }
);

export interface Version {
	id: string;
	name: string;
	author: string;
	day: string;
	likes: number;
	parent: string;
	status: Status;
	why: string;
}

export interface Guide extends GuideSummary {
	extra: Card[];
	early: Card[];
	picks: string[]; // time-warp cards
	heroes: string[];
	timing: string;
	tips: string;
	source: string;
	en: { timing: string; tips: string } | null; // our own guides are translated
	license: string;
	text: string;
	suggest: Card[];
	liked: boolean;
	mine: boolean; // published from this browser
	turns: TurnRow[];
	parent: { id: string; name: string; author: string } | null;
	by: { id: string; name: string; author: string } | null;
	line: Version[];
}

export interface CardRow {
	name: string;
	tier: number;
	boards: number;
	share: number;
	avg_place: number;
	top4: number;
	interval: Interval;
	places: Places;
	tribes: Tribe[];
}

export interface CardList {
	boards: number;
	builds: string[];
	cards: CardRow[];
}

export interface CardPage {
	name: string;
	tier: number;
	tribes: Tribe[];
	usage: Omit<CardRow, 'places' | 'tribes'> | null;
	places: Places;
	together: [name: string, tier: number, share: number][];
	guides: (GuideSummary & { role: 'core' | 'extra' })[];
}

export interface Pool {
	cards: [name: string, tier: number, tribes: string[]][];
	heroes: string[];
	picks: string[];
}

export interface Check {
	error: string;
	name?: string;
	tribes?: string[];
	core?: Card[];
	extra?: Card[];
	heroes?: string[];
	unknown?: string[];
	hints: string[];
}

export interface Peer {
	url: string;
	checked: string | null;
	error: string | null;
}

export interface Nodes {
	totals: Totals;
	peers: Peer[];
}
