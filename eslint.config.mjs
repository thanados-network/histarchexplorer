import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const js = require("./histarchexplorer/static/node_modules/@eslint/js");
const globals = require("./histarchexplorer/static/node_modules/globals");

export default [
  {
    ignores: [
      "**/node_modules/**",
      "histarchexplorer/static/css/**",
      "histarchexplorer/static/images/**",
      "histarchexplorer/static/fonts/**",
      "histarchexplorer/templates/**",
      "htmlcov/**",
      "instance/**",
      ".venv/**",
      "**/*.min.js",
    ],
  },
  {
    files: ["histarchexplorer/static/js/**/*.js"],
    ...js.configs.recommended,
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "script",
      globals: {
        ...globals.browser,
        ...globals.es2021,
        bootstrap: "readonly",
        Chart: "readonly",
        Choices: "readonly",
        maplibregl: "readonly",
        Mirador: "readonly",
        Muuri: "readonly",
        noUiSlider: "readonly",
        Sortable: "readonly",
        svgPanZoom: "readonly",
        Tabulator: "readonly",
        tinymce: "readonly",
        TomSelect: "readonly",
      },
    },
    rules: {
      ...js.configs.recommended.rules,
      "max-len": [
        "error",
        {
          code: 120,
          ignoreUrls: true,
          ignoreStrings: true,
          ignoreTemplateLiterals: true,
          ignoreRegExpLiterals: true,
        },
      ],
      "no-unused-vars": ["warn", { args: "none", caughtErrors: "none" }],
      "no-undef": "warn",
      "no-var": "warn",
      "prefer-const": "warn",
      eqeqeq: ["warn", "smart"],
      semi: ["warn", "always"],
    },
  },
];
