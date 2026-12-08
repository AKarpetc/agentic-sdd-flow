// Lints the file's text before and after an edit in one ESLint process; reads JSON on stdin, prints JSON.
// Input: { eslintFrom, mode: 'project' | 'pack', cwd, filePath, before: string | null, after: string }.
import { createRequire } from 'node:module';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const TS_FILE = /\.(?:ts|tsx|mts|cts)$/;
const JS_FILES = ['**/*.js', '**/*.jsx', '**/*.mjs', '**/*.cjs'];
const TS_FILES = ['**/*.ts', '**/*.tsx', '**/*.mts', '**/*.cts'];
const TEST_FILES = ['**/*.test.*', '**/*.spec.*', '**/test/**', '**/tests/**', '**/__tests__/**'];

async function readStdin() {
  const chunks = [];
  for await (const chunk of process.stdin) chunks.push(chunk);
  return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}

const input = await readStdin();
const requireFrom = createRequire(path.join(input.eslintFrom, 'package.json'));

async function load(name) {
  const mod = await import(pathToFileURL(requireFrom.resolve(name)).href);
  return mod.default ?? mod;
}

async function baselineConfig(filePath) {
  const globals = await load('globals');
  const reactHooks = await load('eslint-plugin-react-hooks');
  const noDangerousHtml = {
    selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
    message: 'dangerouslySetInnerHTML is not used.',
  };
  const common = {
    eqeqeq: ['error', 'always', { null: 'ignore' }],
    'no-var': 'error',
    'prefer-const': 'error',
    'no-debugger': 'error',
    'no-dupe-keys': 'error',
    'no-unreachable': 'error',
    'no-fallthrough': 'error',
    'react-hooks/rules-of-hooks': 'error',
    'react-hooks/exhaustive-deps': 'error',
  };
  const unused = ['error', { args: 'after-used', ignoreRestSiblings: true, caughtErrors: 'none' }];
  const configs = [
    { linterOptions: { reportUnusedDisableDirectives: 'off' } },
    {
      files: JS_FILES,
      languageOptions: {
        ecmaVersion: 'latest',
        sourceType: 'module',
        parserOptions: { ecmaFeatures: { jsx: true } },
        globals: { ...globals.browser, ...globals.node, ...globals.serviceworker },
      },
      plugins: { 'react-hooks': reactHooks },
      rules: { ...common, 'no-undef': 'error', 'no-unused-vars': unused, 'no-restricted-syntax': ['error', noDangerousHtml] },
    },
    { files: ['**/*.cjs'], languageOptions: { sourceType: 'commonjs' } },
    { files: TEST_FILES, languageOptions: { globals: { ...globals.vitest, ...globals.jest } } },
  ];
  if (TS_FILE.test(filePath)) {
    const tseslint = await load('typescript-eslint');
    configs.push({
      files: TS_FILES,
      languageOptions: { parser: tseslint.parser, parserOptions: { ecmaFeatures: { jsx: true } } },
      plugins: { '@typescript-eslint': tseslint.plugin, 'react-hooks': reactHooks },
      rules: {
        ...common,
        '@typescript-eslint/no-unused-vars': unused,
        '@typescript-eslint/ban-ts-comment': 'error',
        '@typescript-eslint/no-explicit-any': 'error',
        'no-restricted-syntax': [
          'error',
          { selector: 'TSEnumDeclaration', message: 'No enum: use a union of string literals or an as const object.' },
          noDangerousHtml,
        ],
      },
    });
  }
  return configs;
}

async function makeLinter() {
  const eslint = await load('eslint');
  if (input.mode === 'project') {
    const ESLintClass = eslint.loadESLint ? await eslint.loadESLint({ cwd: input.cwd }) : eslint.ESLint;
    return new ESLintClass({ cwd: input.cwd });
  }
  return new eslint.ESLint({
    cwd: input.cwd,
    overrideConfigFile: true,
    overrideConfig: await baselineConfig(input.filePath),
  });
}

const linter = await makeLinter();

async function lint(text) {
  if (text === null || text === undefined) return [];
  const [result] = await linter.lintText(text, { filePath: input.filePath });
  return (result?.messages ?? [])
    .filter((m) => m.ruleId || m.fatal)
    .map((m) => ({ rule: m.ruleId ?? 'parse-error', line: m.line ?? 0, message: m.message }));
}

process.stdout.write(JSON.stringify({ before: await lint(input.before), after: await lint(input.after) }));
