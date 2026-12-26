import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
// From 'vitest/config', NOT 'vite'. Vite's own UserConfig has no `test`
// key, so importing defineConfig from 'vite' typechecks everything except
// the test block — which then fails with "Object literal may only specify
// known properties". Same function, wider type.
//
// This import is also what forces vitest and vite to be VERSION-ALIGNED, and
// that alignment is not cosmetic. `vite` is a plain dependency of vitest, not
// a peer dependency, so a vitest whose range excludes our vite gets its own
// nested copy — silently, with no ERESOLVE — and then `npm run test` runs the
// suite through one Vite while `npm run dev` and `npm run build` use another.
// Two bundlers on the same source. tsc reports it as "no overload matches"
// on the plugins array, which reads like a nominal-typing nuisance and is
// actually an accurate report of two Vites on disk.
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    // BUILD OUTPUT GOES IN /static/, NOT VITE'S DEFAULT /assets/.
    //
    // Pages and files must not share a path. This app used to have pages under
    // /assets/, exactly where Vite puts its files, and nginx's cache rule for
    // the files matched first. Every reload of such a page was a 404 in
    // production while every link to it worked, because client-side navigation
    // never reaches the server.
    //
    // Those pages are gone. The separate folder stays, so that no page name
    // anyone picks in future can bring the same bug back.
    assetsDir: 'static',
  },
  server: {
    port: 5173,
    // NO PROXY, deliberately. Proxying /api to the backend would make the
    // browser treat requests as same-origin, so CORS would never be exercised
    // in development — and would then fail in production, where the frontend
    // is served from a different origin. Talking cross-origin from the start
    // means CORS is configured because it had to be, not discovered on deploy.
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./tests/setup.ts'],
  },
})
