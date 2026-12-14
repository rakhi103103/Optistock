// Page menu. Roles follow brief sections 4 and 6; items a role cannot open are hidden.
const ANY = ['owner', 'manager', 'viewer'];

export const NAV_SECTIONS = [
  {
    title: 'Overview',
    items: [
      { path: '/', label: 'Dashboard', icon: 'home', roles: ANY },
      { path: '/forecast', label: 'Forecast', icon: 'forecast', roles: ANY },
      { path: '/alerts', label: 'Alerts', icon: 'bell', roles: ANY },
    ],
  },
  {
    title: 'Stock',
    items: [
      { path: '/inventory', label: 'Inventory & risk', icon: 'box', roles: ANY },
      { path: '/reorder', label: 'Reorder', icon: 'cart', roles: ANY },
      { path: '/dead-stock', label: 'Dead stock', icon: 'archive', roles: ANY },
      { path: '/suppliers', label: 'Suppliers', icon: 'truck', roles: ANY },
    ],
  },
  {
    title: 'Decide',
    items: [
      { path: '/pricing', label: 'Pricing', icon: 'tag', roles: ANY },
      { path: '/what-if', label: 'What-if lab', icon: 'sliders', roles: ['owner', 'manager'] },
      { path: '/performance', label: 'Model performance', icon: 'activity', roles: ANY },
    ],
  },
  {
    title: 'Setup',
    items: [
      { path: '/upload', label: 'Upload data', icon: 'upload', roles: ['owner', 'manager'] },
      { path: '/settings', label: 'Settings', icon: 'settings', roles: ANY },
      { path: '/users', label: 'Users', icon: 'users', roles: ['owner'] },
    ],
  },
];

export const ROUTE_ROLES = Object.fromEntries(NAV_SECTIONS.flatMap((s) => s.items).map((i) => [i.path, i.roles]));
