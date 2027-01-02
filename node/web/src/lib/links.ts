// Where the pages send people: the overlay's home and downloads, the networks behind its play advice,
// and the community site the overlay connects to out of the box.

export const REPO = 'https://github.com/lihan3238/TavernCompass';
export const RELEASES = `${REPO}/releases/latest`;
export const NODE_README = `${REPO}/blob/main/node/README.md`;
export const GUIDE_FORMAT = `${REPO}/blob/main/docs/guide-format.md`;
export const COMP_RATING = `${REPO}/blob/main/docs/comp-rating.md`;
export const PROTOCOL = `${REPO}/blob/main/docs/protocol.md`;
export const NODES = `${REPO}/blob/main/docs/decentralization.md`;
export const TRAIN = `${REPO}/issues/5`;

export const HUGGING_FACE = 'https://huggingface.co/TavernCompass';
export const LEADERBOARD = 'https://huggingface.co/spaces/TavernCompass/Top4Bench';

/** Whether the visitor is on a Mac: which download and which paths to show. */
export const MAC = navigator.userAgent.includes('Macintosh');
export const CONFIG = MAC
	? '~/Library/Application Support/TavernCompass/config.json'
	: String.raw`%APPDATA%\TavernCompass\config.json`;

/** The site a new overlay syncs with before the player changes anything. */
export const DEFAULT_SITE = 'https://bg.lihan3238.com';
