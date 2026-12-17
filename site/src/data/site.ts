// Site-wide content you'll want to edit without touching page code.

// Shown as a mailto link in the Contact section. Leave empty to hide the email link.
// TODO(Samuel): confirm which address to publish (it will be visible to spam bots).
export const CONTACT_EMAIL = '';

// About section, one string per paragraph. TODO(Samuel): rewrite in your own words.
export const ABOUT = [
	'The Samwich Shop is a small home workshop where projects get made for friends, family and the occasional neighbor: printed, cut, shaped or coded.',
	'Nothing here is for sale online. If you have an account, you can send a print job straight to the shop queue.',
];

// The crafts on the "menu board". Order = order on the page.
export const MENU = [
	{
		name: '3D printing',
		blurb: 'Functional parts, gifts and prototypes, printed in-house.',
		detail: 'Bambu Lab P1S "Telemachus", H3C "Mordecai" and A1 "Remy".',
	},
	{
		name: 'Woodworking',
		blurb: 'Furniture, boards and shop projects.',
	},
	{
		name: 'Metalworking',
		blurb: 'Brackets, fixtures and repairs.',
	},
	{
		name: 'Software',
		blurb: 'Small tools and automations, like the print queue behind this site.',
	},
];
