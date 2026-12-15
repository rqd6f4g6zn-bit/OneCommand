# Exceed-expectations additions for WordPress sites

Part of the `exceed-expectations` skill, loaded only when the spec needs it (`skill-catalog.py read exceed-expectations/wordpress --phase N`).

Applies when the spec has a `wordpress` section.

All in the block theme `wordpress/themes/<theme>/` or the site plugin — no extra plugins.

| Next.js addition | WordPress equivalent |
|---|---|
| Dark mode (next-themes) | Style variation `styles/<name>.json` (e.g. `styles/nacht.json`, own palette with tested contrast). Check it visually in the UI tour: switch the variation, screenshot every page template |
| `error.tsx` / `not-found.tsx` | `templates/404.html` in the brand look: short message, search block, links to the main pages |
| PWA manifest / icons | Site icon set in `seed.php` (`site_icon` option, ≥ 512 px image) and `<meta name="theme-color">` from the brand palette (`wp_head`) |
| Component variants | Block style variations (`register_block_style()` or `styles/blocks/*.json`) for buttons, groups, images — instead of custom CSS classes editors must remember |
| Sitemap / robots | Core `/wp-sitemap.xml` and `robots.txt` — verify they list the CPTs, exclude test-only content |
| robots.txt AI block (step 8) | Unless the spec sets `"ai_training": "allow"`: in the site plugin, a `robots_txt` filter that prepends the training-crawler group from step 8 (`Disallow: /` for those bots only, `User-agent: *` stays open); `wp_head` prints `<meta name="tdm-reservation" content="1">`; `ai.txt` and `.well-known/tdmrep.json` as static files in the web root (or served by an `init` rewrite when the root is not writable) |

- **Editor experience**: page patterns locked where layout matters (`"templateLock": "contentOnly"` on the
  pattern's group), `template` + `template_lock` on CPTs (menu item, team member) so editors fill fields
  instead of building layouts; pattern category named after the brand.
- **Mobile menu exit animation**: core/navigation removes `is-menu-open` instantly, so a CSS transition only
  runs on open. When the class disappears (MutationObserver on `.wp-block-navigation__responsive-container`
  in the theme's script), add a closing class (`is-menu-closing`) that keeps the overlay visible while the
  CSS exit transition runs, and remove it on `transitionend`; or accept no exit animation and state that in
  `.onecommand/design.md`. Respect `prefers-reduced-motion`.
