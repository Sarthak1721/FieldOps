/**
 * ESLint configuration.
 *
 * WHY THIS FILE DID NOT EXIST UNTIL NOW, WHICH IS THE POINT OF IT
 *
 * `"lint": "eslint ."` has been in package.json since Phase 7A. `eslint` and
 * `typescript-eslint` have been installed, pinned and lockfile-tracked since
 * Phase 7A. The script had never once been run, and could not have been: with
 * no config file, ESLint 9 exits 2 immediately.
 *
 * That is the fourth check this project has found that LOOKED like coverage
 * from the outside and was not — after `npm run build` (in no task list, which
 * is how a stylesheet shipped uncompiled), the browser checks (deferred until
 * they were three phases behind), and commit-subject distinctness (verified
 * every round by someone happening to look). A declared script that has never
 * executed is worse than no script, because it reads as a gate.
 *
 * The durable fix is not this file. It is CI, which runs it whether or not
 * anyone remembers.
 */

import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import tseslint from 'typescript-eslint'

export default tseslint.config(
  // Flat config has no implicit ignores beyond node_modules, so build output
  // has to be named. Linting dist/ means linting minified vendor code: pages
  // of meaningless errors that train people to ignore the tool.
  { ignores: ['dist/**', 'coverage/**'] },

  js.configs.recommended,

  // SYNTACTIC rules only, not `recommendedTypeChecked`. Type-aware linting
  // catches genuinely more (floating promises, unsafe member access) and costs
  // a full type-check per run plus a parserOptions.project that has to track
  // the tsconfig split below. Worth adding deliberately once this baseline is
  // green — not worth bundling into the commit that makes lint run at all.
  ...tseslint.configs.recommended,

  {
    files: ['**/*.{ts,tsx}'],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    plugins: { 'react-hooks': reactHooks },
    rules: {
      // THE RULE THAT EARNS THE WHOLE FILE. Calling a hook conditionally
      // breaks React's ordering assumption, and the symptom is not an error
      // at the call site — it is state from one component appearing in
      // another, intermittently, under conditions nobody can reproduce.
      // TypeScript cannot see it. This can.
      'react-hooks/rules-of-hooks': 'error',

      // A warning locally, an error in CI (`--max-warnings 0`). Missing
      // dependencies produce stale closures — an effect that reads the value
      // a variable had on first render forever — and the false-positive rate
      // is high enough that failing a developer's editor on it is a good way
      // to get the rule disabled.
      'react-hooks/exhaustive-deps': 'warn',

      // TypeScript's noUnusedLocals already covers this and reports it more
      // precisely. Leaving both on means two tools disagreeing about the same
      // line, which is how a rule gets switched off in irritation.
      '@typescript-eslint/no-unused-vars': 'off',
    },
  },

  {
    // Test files run under Vitest, so they have globals the browser does not.
    // Scoping them HERE rather than globally is the same separation the
    // tsconfig split makes: application code must not be able to reach
    // `describe` or `expect`, because those exist only in the test runner and
    // calling one in a component throws in a user's browser.
    files: ['tests/**/*.{ts,tsx}'],
    languageOptions: {
      globals: { ...globals.browser, ...globals.node },
    },
  },

  {
    // Config files run in Node, not the browser.
    files: ['*.config.{js,ts}'],
    languageOptions: { globals: globals.node },
  },
)
