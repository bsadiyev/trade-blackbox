// Web Awesome draws its system icons (steppers, chevrons, check, clear) by fetching data: URLs, which the
// pages' Content-Security-Policy blocks (connect-src 'self'). The icons the bundled components use are served
// as files from the program itself instead. ICON_URLS is filled in by build.mjs.
import { registerIconLibrary } from '@awesome.me/webawesome/dist/components/icon/library.js';

const urls = ICON_URLS;

function resolve(name, _family, variant = 'solid') {
  const key = [`${variant}-${name}`, `solid-${name}`, `regular-${name}`].find((k) => k in urls)
    || 'regular-circle-question';
  return new URL(urls[key], document.baseURI).href;
}

const library = {
  resolver: resolve,
  mutator: (svg) => {
    if (!svg.hasAttribute('fill')) svg.setAttribute('fill', 'currentColor');
  },
};
registerIconLibrary('system', library);
// The default library loads Font Awesome from its CDN; point it at the same files, so a plain <wa-icon>
// never tries an outside address (the pages make no external requests, D29).
registerIconLibrary('default', library);
