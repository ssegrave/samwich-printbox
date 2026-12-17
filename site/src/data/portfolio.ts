// Portfolio ("Fresh off the bench") items for the home page.
//
// To add a real one: put the photo in site/public/portfolio/ (JPEG or WebP, about 1200px wide),
// then fill in an entry below with `image: '/portfolio/<file>'` and a short `alt` describing
// the photo. Entries without an image show a placeholder tile.
// Craft must match a MENU name in site.ts (used for the small label on the tile).

export interface PortfolioItem {
	title: string;
	craft: string;
	caption?: string;
	image?: string; // path under public/, e.g. '/portfolio/walnut-board.webp'
	alt?: string; // required when image is set
}

export const PORTFOLIO: PortfolioItem[] = [
	{ title: 'Project name', craft: '3D printing' },
	{ title: 'Project name', craft: 'Woodworking' },
	{ title: 'Project name', craft: '3D printing' },
	{ title: 'Project name', craft: 'Metalworking' },
	{ title: 'Project name', craft: 'Software' },
	{ title: 'Project name', craft: '3D printing' },
];
