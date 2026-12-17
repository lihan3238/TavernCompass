// Shapes of /api/v2/web/* (node/compassnode/views.py; docs/protocol.md, 网页).

export type Card = [name: string, tier: number];
export type Places = number[]; // games by final place 1..8
export type Interval = [number, number] | null;

export interface Tribe {
	key: string;
	zh: string;
}

export interface Totals {
	games: number;
	players: number;
	guides: number;
	items: number;
	peers: number;
}

export interface Site {
	name: string;
	totals: Totals;
	builds: string[];
	licenses: string[];
}

/** The overlay release this site mirrors (/api/v2/release/latest.json). */
export interface Release {
	version: string;
	file: string;
	size: number;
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
	source: string;
	builds: string[];
	games: number;
	heroes: Hero[];
}

export interface Rating {
	tier: string | null;
	firm: boolean;
	games: number;
	n_eff: number;
	delta: number;
	final_games: number;
	final_avg: number | null;
	final_top4: number | null;
}

// "active", or "retired" with a reason (taverncompass.ratings.REASONS): gone, weak, idle, better.
export type Status = 'active' | 'retired';

export interface GuideRating extends Rating {
	sd: number;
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
	extra: number;
	likes: number;
	versions: number;
	root: string;
	parent: string;
	author_rating: string;
	why: string;
	places: Places;
}

export interface GuideList {
	guides: GuideSummary[];
	tribes: Tribe[];
}

export interface TurnRow {
	turn: number;
	games: number;
	n_eff: number;
	mean: number | null;
	interval: Interval;
}

export interface Version {
	id: string;
	name: string;
	author: string;
	key: string;
	day: string;
	likes: number;
	parent: string;
	status: Status;
	reason: string;
	why: string;
	tier: string | null;
	firm: boolean;
	games: number;
}

export interface Guide extends Omit<GuideSummary, 'extra' | 'parent'> {
	extra: Card[];
	trinkets: string[];
	heroes: string[];
	timing: string;
	tips: string;
	source: string;
	license: string;
	text: string;
	suggest: Card[];
	liked: boolean;
	turns: TurnRow[];
	final_places: Places;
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
	boards: number;
	builds: string[];
	usage: CardRow | null;
	places: Places;
	together: [name: string, tier: number, share: number][];
	guides: (GuideSummary & { role: 'core' | 'extra' })[];
}

export interface Pool {
	cards: [name: string, tier: number, tribes: string[]][];
	heroes: string[];
	trinkets: string[];
}

export interface Check {
	error: string;
	name?: string;
	tribes?: string[];
	core?: Card[];
	extra?: Card[];
	heroes?: string[];
	unknown?: string[];
	completeness: number;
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
