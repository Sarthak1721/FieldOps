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
    // BUILT ASSETS GO IN /static/, NOT VITE'S DEFAULT /assets/.
    //
    // The default collides with this application's own route namespace.
    // App.tsx declares /assets/:assetId, /assets/new and /assets/:assetId/edit,
    // and Vite would emit index-BZyUPVRU.js into the same /assets/ path — two
    // unrelated meanings of one word, distinguishable only by guessing which
    // requests are files.
    //
    // That collision produced a real bug: nginx's cache rule for /assets/
    // prefix-matched ahead of the SPA fallback, so every reload of an asset
    // detail page 404d in production while every in-app link worked, because
    // client-side navigation never reaches the server.
    //
    // The fix could have been a regex matching asset-shaped filenames. This is
    // better: separate namespaces need no rule to tell them apart, and a
    // future route like /assets/export.csv would defeat any extension list.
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
