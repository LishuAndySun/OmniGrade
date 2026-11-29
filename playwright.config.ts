import { defineConfig } from '@playwright/test';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export default defineConfig({
  testDir: './tests/browser',
  use: { baseURL: 'http://127.0.0.1:8011' },
  webServer: {
    command: '.venv/bin/python -m uvicorn backend.api:local_app --factory --port 8011',
    url: 'http://127.0.0.1:8011',
    env: { OMNIGRADE_DB: join(mkdtempSync(join(tmpdir(), 'omnigrade-')), 'test.sqlite3') },
  },
});