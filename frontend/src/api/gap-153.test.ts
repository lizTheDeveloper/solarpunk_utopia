/**
 * GAP-153: Adaptive ValueFlows sync.
 *
 * Data read or created while online must be upserted into the local SQLite
 * cache before being returned, so that switching to local-first mode
 * (setPreferLocal(true)) or going offline does not silently lose it.
 *
 * The hardware boundary (the native Capacitor SQLite plugin) is faked in
 * test with node:sqlite running the same local schema; LocalValueFlowsAPI
 * and AdaptiveValueFlowsAPI run for real against that fake.
 */
import { describe, it, expect, vi, beforeAll } from 'vitest';
import { createRequire } from 'node:module';
import { AdaptiveValueFlowsAPI } from './adaptive-valueflows';
import { LocalValueFlowsAPI } from '../storage/local-api';
import type { LocalDatabase } from '../storage/sqlite';
import type {
  Agent,
  Listing,
  Exchange,
  EconomicEvent,
} from '../types/valueflows';

// node:sqlite is loaded via createRequire because vitest's jsdom pipeline
// does not externalize the newer node: builtins on static import.
const require_ = createRequire(import.meta.url);
const { DatabaseSync } = require_('node:sqlite') as typeof import('node:sqlite');

// Mirrors the local schema in src/storage/sqlite.ts (the tables the sync
// paths touch). Kept in sync with the product schema on purpose.
const FAKE_SCHEMA = `
PRAGMA foreign_keys = ON;
CREATE TABLE agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    agent_type TEXT NOT NULL CHECK(agent_type IN ('person', 'group', 'place')),
    description TEXT,
    image_url TEXT,
    primary_location_id TEXT,
    contact_info TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    author TEXT,
    signature TEXT
);
CREATE TABLE resource_specs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT,
    subcategory TEXT,
    image_url TEXT,
    default_unit TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    author TEXT,
    signature TEXT
);
CREATE TABLE listings (
    id TEXT PRIMARY KEY,
    listing_type TEXT NOT NULL CHECK(listing_type IN ('offer', 'need')),
    resource_spec_id TEXT NOT NULL,
    agent_id TEXT,
    location_id TEXT,
    quantity REAL NOT NULL DEFAULT 1.0,
    unit TEXT NOT NULL DEFAULT 'items',
    available_from TEXT,
    available_until TEXT,
    title TEXT,
    description TEXT,
    image_url TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'fulfilled', 'expired', 'cancelled')),
    resource_instance_id TEXT,
    community_id TEXT,
    visibility TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    author TEXT,
    signature TEXT,
    FOREIGN KEY (resource_spec_id) REFERENCES resource_specs(id),
    FOREIGN KEY (agent_id) REFERENCES agents(id)
);
CREATE TABLE exchanges (
    id TEXT PRIMARY KEY,
    match_id TEXT,
    provider_id TEXT NOT NULL,
    receiver_id TEXT NOT NULL,
    resource_spec_id TEXT NOT NULL,
    quantity REAL NOT NULL,
    unit TEXT NOT NULL,
    location_id TEXT,
    scheduled_start TEXT,
    scheduled_end TEXT,
    status TEXT NOT NULL DEFAULT 'planned',
    constraints TEXT,
    notes TEXT,
    provider_completed INTEGER NOT NULL DEFAULT 0,
    receiver_completed INTEGER NOT NULL DEFAULT 0,
    provider_event_id TEXT,
    receiver_event_id TEXT,
    community_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    author TEXT,
    signature TEXT,
    FOREIGN KEY (provider_id) REFERENCES agents(id),
    FOREIGN KEY (receiver_id) REFERENCES agents(id),
    FOREIGN KEY (resource_spec_id) REFERENCES resource_specs(id)
);
CREATE TABLE events (
    id TEXT PRIMARY KEY,
    action TEXT NOT NULL,
    resource_spec_id TEXT,
    quantity REAL,
    unit TEXT,
    agent_id TEXT NOT NULL,
    to_agent_id TEXT,
    from_agent_id TEXT,
    location_id TEXT,
    occurred_at TEXT NOT NULL,
    exchange_id TEXT,
    note TEXT,
    image_url TEXT,
    created_at TEXT NOT NULL,
    author TEXT,
    signature TEXT,
    FOREIGN KEY (resource_spec_id) REFERENCES resource_specs(id),
    FOREIGN KEY (agent_id) REFERENCES agents(id),
    FOREIGN KEY (exchange_id) REFERENCES exchanges(id)
);
CREATE TABLE sync_queue (
    id TEXT PRIMARY KEY,
    table_name TEXT NOT NULL,
    record_id TEXT NOT NULL,
    operation TEXT NOT NULL CHECK(operation IN ('insert', 'update', 'delete')),
    data TEXT,
    created_at TEXT NOT NULL,
    synced INTEGER NOT NULL DEFAULT 0
);
`;

function openFakeDb() {
  const db = new DatabaseSync(':memory:');
  db.exec(FAKE_SCHEMA);
  return {
    db,
    api: {
      query: (sql: string, params: unknown[] = []) => {
        const stmt = db.prepare(sql);
        return params.length ? stmt.all(...(params as [])) : stmt.all();
      },
      execute: (sql: string, params: unknown[] = []) => {
        const stmt = db.prepare(sql);
        if (params.length) stmt.run(...(params as []));
        else stmt.run();
      },
      insert: (sql: string, params: unknown[] = []) => {
        const stmt = db.prepare(sql);
        const result = params.length ? stmt.run(...(params as [])) : stmt.run();
        return String(result.lastInsertRowid ?? '');
      },
      queueSync: async () => undefined,
      close: async () => db.close(),
    },
  };
}

const NOW = new Date().toISOString();

const AGENT: Agent = {
  id: 'agent:online-alice',
  name: 'Alice',
  type: 'person',
  created_at: NOW,
};

const AGENT_B: Agent = {
  id: 'agent:online-bob',
  name: 'Bob',
  type: 'person',
  created_at: NOW,
};

const LISTING: Listing = {
  id: 'listing:online-1',
  listing_type: 'offer',
  agent_id: AGENT.id,
  resource_spec_id: 'spec:1',
  quantity: 5,
  unit: 'kg',
  title: 'Fresh tomatoes',
  status: 'active',
  visibility: 'my_cell',
  created_at: NOW,
  updated_at: NOW,
};

const EXCHANGE: Exchange = {
  id: 'exchange:online-1',
  name: 'Exchange 1',
  provider_id: AGENT.id,
  receiver_id: AGENT_B.id,
  resource_specification_id: 'spec:1',
  quantity: 2,
  unit: 'kg',
  status: 'in_progress',
  events: [],
  created_at: NOW,
  updated_at: NOW,
};

const EVENT: EconomicEvent = {
  id: 'event:online-1',
  action: 'transfer',
  provider_id: AGENT.id,
  receiver_id: AGENT_B.id,
  resource_specification_id: 'spec:1',
  quantity: 2,
  unit: 'kg',
  timestamp: NOW,
};

beforeAll(() => {
  Object.defineProperty(window.navigator, 'onLine', {
    value: true,
    configurable: true,
  });

  (globalThis as any).fetch = vi.fn(
    async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? 'GET').toUpperCase();
      const json = (data: unknown) => ({
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => data,
      });
      const body = () => JSON.parse(init!.body as string);

      if (url.endsWith('/agents') && method === 'GET') {
        return json([AGENT, AGENT_B]);
      }
      if (url.endsWith('/agents') && method === 'POST') {
        return json({ ...body(), created_at: NOW });
      }
      if (url.endsWith('/listings') && method === 'GET') {
        return json([LISTING]);
      }
      if (url.endsWith('/listings') && method === 'POST') {
        return json({ ...LISTING, ...body(), id: 'listing:online-created' });
      }
      if (url.includes('/listings/') && method === 'PATCH') {
        return json({ ...LISTING, ...body() });
      }
      if (url.includes('/listings/') && method === 'GET') {
        return json(LISTING);
      }
      if (url.endsWith('/exchanges') && method === 'GET') {
        return json([EXCHANGE]);
      }
      if (url.endsWith('/exchanges') && method === 'POST') {
        return json({ ...EXCHANGE, ...body(), id: 'exchange:online-created' });
      }
      if (url.endsWith('/events') && method === 'POST') {
        return json({ ...EVENT, ...body(), id: 'event:online-created' });
      }
      throw new Error(`Unexpected fetch in test: ${method} ${url}`);
    }
  );
});

async function makeApi() {
  const { api: fakeDb, db } = openFakeDb();
  // The local cache already knows the resource spec (e.g. from an earlier
  // online sync); exchanges and events reference it.
  db.prepare(
    `INSERT INTO resource_specs (id, name, category, created_at)
     VALUES ('spec:1', 'Tomatoes', 'food', ?)`
  ).run(NOW);

  const local = new LocalValueFlowsAPI();
  await local.initialize(fakeDb as unknown as LocalDatabase);
  return new AdaptiveValueFlowsAPI(local);
}

describe('GAP-153: online data is cached locally before being returned', () => {
  it('getListings read online is available after setPreferLocal(true)', async () => {
    const api = await makeApi();

    // The listing references an agent; an earlier online read (or this one)
    // keeps the agents in the local cache for the FK.
    await api.getAgents();

    const online = await api.getListings();
    expect(online.map((l) => l.id)).toContain(LISTING.id);

    api.setPreferLocal(true);
    const fromLocal = await api.getListings();
    expect(fromLocal).toHaveLength(1);
    expect(fromLocal[0]).toMatchObject(LISTING);
  });

  it('createListing online can be read back from the local cache by id', async () => {
    const api = await makeApi();

    await api.getAgents();

    const created = await api.createListing({
      listing_type: 'offer',
      agent_id: AGENT.id,
      resource_spec_id: 'spec:1',
      quantity: 3,
      unit: 'kg',
      title: 'Cucumber offer',
    });
    expect(created.id).toBe('listing:online-created');

    api.setPreferLocal(true);
    const fromLocal = await api.getListing(created.id);
    expect(fromLocal.id).toBe(created.id);
    expect(fromLocal.title).toBe('Cucumber offer');
  });

  it('createAgent online can be read back from the local cache by id', async () => {
    const api = await makeApi();

    const created = await api.createAgent({
      id: 'agent:online-new',
      name: 'New Person',
      type: 'person',
    });
    expect(created.id).toBe('agent:online-new');

    api.setPreferLocal(true);
    const fromLocal = await api.getAgent(created.id);
    expect(fromLocal.id).toBe('agent:online-new');
    expect(fromLocal.name).toBe('New Person');
  });

  it('createExchange online appears in local getExchanges()', async () => {
    const api = await makeApi();

    // Earlier online reads populate the cache with the agents the exchange
    // references (the local schema enforces the FK).
    await api.getAgents();

    const created = await api.createExchange({
      name: 'New exchange',
      provider_id: AGENT.id,
      receiver_id: AGENT_B.id,
      resource_specification_id: 'spec:1',
      quantity: 2,
      unit: 'kg',
    });
    expect(created.id).toBe('exchange:online-created');

    api.setPreferLocal(true);
    const fromLocal = await api.getExchanges();
    expect(fromLocal.map((e) => e.id)).toContain('exchange:online-created');
  });

  it('createEvent online appears under its exchange in local getExchanges()', async () => {
    const api = await makeApi();

    // Populate the local cache with the agents and the exchange the event
    // belongs to (as previous online reads would have).
    await api.getAgents();
    await api.getExchanges();

    const created = await api.createEvent({
      action: 'transfer',
      provider_id: AGENT.id,
      receiver_id: AGENT_B.id,
      resource_specification_id: 'spec:1',
      quantity: 2,
      unit: 'kg',
      exchange_id: EXCHANGE.id,
    });
    expect(created.id).toBe('event:online-created');

    api.setPreferLocal(true);
    const fromLocal = await api.getExchanges();
    const exchange = fromLocal.find((e) => e.id === EXCHANGE.id);
    expect(exchange).toBeDefined();
    expect(
      exchange!.events.map((e) => e.id)
    ).toContain('event:online-created');
  });

  it('updateListing online is reflected in the local cache', async () => {
    const api = await makeApi();

    await api.getAgents();
    await api.getListings();

    const updated = await api.updateListing(LISTING.id, {
      title: 'Updated title',
    });
    expect(updated.title).toBe('Updated title');

    api.setPreferLocal(true);
    const fromLocal = await api.getListing(LISTING.id);
    expect(fromLocal.title).toBe('Updated title');
  });
});
