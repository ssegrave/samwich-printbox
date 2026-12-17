// Site-wide content you'll want to edit without touching page code.

// Shown as a mailto link in the Contact section. Leave empty to hide the email link.
// Visible to spam bots once published.
export const CONTACT_EMAIL = 'samuelsegrave@gmail.com';

// About section, one string per paragraph. PLACEHOLDER text - TODO(Samuel): rewrite in your own words.
export const ABOUT = [
	'The Samwich Shop started the way most workshops do: one tool, one project, and a garage that slowly ran out of floor space. These days it is a small home shop where ideas get built to order, stacked high and served fresh.',
	'Some days that means a run of printed parts, other days a cutting board or a little piece of software to keep it all organized. Every project gets the same treatment: measured twice, made with care, and handed over warm.',
	'Nothing here is for sale online. If you have an account, you can send a print job straight to the shop queue; otherwise, say hello below.',
];

// Cards in the Services section. Order = order on the page.
export const SERVICES: {
	name: string;
	blurb: string;
	detail?: string;
	link?: { href: string; text: string };
}[] = [
	{
		name: '3D Printing',
		blurb: 'Functional parts, gifts and prototypes, printed in-house.',
		detail: 'Bambu Lab P1S "Telemachus", H3C "Mordecai" and A1 "Remy".',
		link: { href: '#order', text: 'Send a print job' },
	},
	{
		name: 'Woodworking',
		blurb: 'Furniture, cutting boards and shop projects, built by hand.',
	},
	{
		name: 'Software',
		blurb: 'Small tools and automations, like the print queue behind this site.',
	},
];

// "Order up" section: how the self-serve print queue works. Order = order on the page.
export const ORDER_STEPS = [
	{
		name: 'Slice it',
		text: 'Set up your model in Bambu Studio or OrcaSlicer and export the sliced plate (.gcode.3mf).',
	},
	{
		name: 'Send it',
		text: 'Sign in and upload the file. It is checked automatically and lands in the shop queue.',
	},
	{
		name: 'Pick it up',
		text: 'Samuel confirms the filament and starts the print. Follow its status on your uploads page.',
	},
];
