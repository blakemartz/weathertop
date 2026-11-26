import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import { defineConfig, globalIgnores } from "eslint/config";
import globals from "globals";
import tseslint from "typescript-eslint";

export default defineConfig([
  // schema.d.ts is generated from api/openapi.yaml (scripts/run.sh ui-api).
  globalIgnores(["dist", "node_modules", "src/api/schema.d.ts"]),
  {
    files: ["**/*.{ts,tsx}"],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat["recommended-latest"],
      reactRefresh.configs.vite,
    ],
    languageOptions: { ecmaVersion: 2022, globals: globals.browser },
  },
  {
    // shadcn/ui components, copied in as the CLI writes them: they export their variants next to the
    // component, which only costs a full reload instead of a fast refresh when one is edited.
    // shadcn/ui components, and the docs' page registry (a list of its page components).
    files: ["src/components/ui/**", "src/features/learn/pages.tsx"],
    rules: { "react-refresh/only-export-components": "off" },
  },
]);
