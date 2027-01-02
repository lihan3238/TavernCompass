// Shapes of /api/web/* (node/compassnode/views.py; docs/protocol.md, 网页).

export type Card = [name: string, tier: number];
export type Places = number[]; // games by final place 1..8 (a hero's: shares of a place not known)
export type Interval = [number, number];

export interface Tribe {
	key: string;
	zh: string;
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

// A place of a guide's final board: the card it waits for, what holds it until then, and what is better still but comes by luck.
export interface Place {
	card: Card;
	times: number;
	core: boolean;
	until: Card[];
	luck: Card[];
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

// In a list: also its place in the order they came in, and its other cards (to search).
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

// The cards of a guide.
export interface Lists {
	core: Card[];
	extra: Card[];
	early: Card[];
	board: Place[];
	aside: string[]; // what its author says beside the final board
	picks: string[]; // time-warp cards
	heroes: string[];
}

export interface Guide extends GuideSummary, Lists {
	timing: string;
	tips: string;
	source: string;
	en: { timing: string; tips: string; aside: string[] } | null; // our own guides are translated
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
	games: number;
	share: number;
	avg_place: number;
	top4: number;
	interval: Interval;
	places: Places;
	tribes: Tribe[];
}

export interface CardList {
	games: number;
	builds: string[];
	cards: CardRow[];
}

export interface CardPage {
	name: string;
	tier: number;
	tribes: Tribe[];
	spell: boolean;
	usage: Omit<CardRow, 'tribes'> | null;
	together: [name: string, tier: number, share: number][];
	guides: (GuideSummary & { role: 'core' | 'extra' | 'early' })[];
}

export interface Pool {
	cards: [name: string, tier: number, tribes: string[]][];
	heroes: string[];
	picks: string[];
}

// The publish form's check; `name` and what follows once the text has a guide in it.
export type Check = { error: string; hints: string[] } & (
	({ name: string; tribes: string[]; unknown: string[] } & Lists) | { name?: undefined }
);

export interface Peer {
	url: string;
	checked: string | null;
	error: string | null;
}

export interface Nodes {
	peers: Peer[];
}
