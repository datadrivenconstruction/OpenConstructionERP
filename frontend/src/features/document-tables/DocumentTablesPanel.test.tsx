import { afterEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("./api", () => ({
  documentTablesApi: {
    listSets: vi.fn(),
    getSet: vi.fn(),
    extract: vi.fn(),
    exportSet: vi.fn(),
    diff: vi.fn(),
    createVersion: vi.fn(),
    listMappings: vi.fn(),
    push: vi.fn(),
    bimSchedule: vi.fn(),
  },
}));

vi.mock("@/features/requirements/api", () => ({
  fetchRequirementSets: vi
    .fn()
    .mockResolvedValue([
      { id: "rs-1", project_id: "proj-1", name: "Door specs" },
    ]),
}));
vi.mock("@/features/bim/api", () => ({
  fetchBIMModels: vi.fn().mockResolvedValue({ items: [], total: 0 }),
}));

vi.mock("@/shared/ui/BOQPicker", () => ({ BOQPicker: () => null }));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) => {
      const fallback = (opts?.defaultValue as string | undefined) ?? key;
      return fallback.replace(/\{\{(\w+)\}\}/g, (_, name: string) =>
        opts && opts[name] !== undefined ? String(opts[name]) : `{{${name}}}`,
      );
    },
  }),
  initReactI18next: { type: "3rdParty", init: () => {} },
}));

import { documentTablesApi } from "./api";
import type { TableSet } from "./api";
import { DocumentTablesPanel } from "./DocumentTablesPanel";

const api = vi.mocked(documentTablesApi);

function renderPanel(
  props: { documentId?: string; modelId?: string } = { documentId: "doc-1" },
) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <DocumentTablesPanel projectId="proj-1" {...props} />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("DocumentTablesPanel", () => {
  it("offers extraction when the document has no table set", async () => {
    api.listSets.mockResolvedValue([]);
    renderPanel();
    expect(await screen.findByText("Find tables")).toBeTruthy();
  });

  it("previews an extracted table and offers the export", async () => {
    mockSet();
    renderPanel();
    expect(
      (await screen.findAllByText("Door schedule")).length,
    ).toBeGreaterThan(0);
    expect(screen.getAllByText("Pos.").length).toBeGreaterThan(0);
    expect(screen.getByText("Export to Excel")).toBeTruthy();
    expect(screen.getByText("Send rows to another module")).toBeTruthy();
  });

  it("maps into a requirement set and gates procurement on an export", async () => {
    mockSet();
    renderPanel();
    const target = await screen.findByLabelText("Target");
    fireEvent.change(target, { target: { value: "requirements" } });
    expect(await screen.findByText("Door specs")).toBeTruthy();
    expect(screen.getByText("Add to requirement set")).toBeTruthy();
    fireEvent.change(target, { target: { value: "procurement" } });
    expect(screen.getByText(/Export the tables first/)).toBeTruthy();
    const create = screen
      .getByText("Create requisition")
      .closest("button") as HTMLButtonElement;
    expect(create.disabled).toBe(true);
  });

  it("builds a schedule from a BIM model", async () => {
    api.listSets.mockResolvedValue([]);
    api.bimSchedule.mockResolvedValue(makeSet());
    api.getSet.mockResolvedValue(makeSet());
    api.listMappings.mockResolvedValue([]);
    renderPanel({ modelId: "model-1" });
    fireEvent.click(await screen.findByText("Build schedule"));
    await waitFor(() =>
      expect(api.bimSchedule).toHaveBeenCalledWith("proj-1", "model-1"),
    );
  });
});

function makeSet(): TableSet {
  const table = {
    index: 0,
    page: 1,
    title: "Door schedule",
    columns: [
      { key: "c0", header: "Pos.", kind: "text" as const },
      { key: "c1", header: "Qty", kind: "number" as const },
    ],
    rows: [{ id: "r1", cells: ["01.01", "12"] }],
    warnings: [],
  };
  const set: TableSet = {
    id: "set-1",
    project_id: "proj-1",
    source_kind: "document",
    source_id: "doc-1",
    source_name: "doors.pdf",
    source_format: "pdf",
    source_version: 1,
    status: "extracted",
    tables: [table],
    selected: [],
    current_tables: [table],
    info: {},
    schedule_document_id: null,
    schedule_version: 0,
    created_at: "2026-01-01T00:00:00Z",
  };
  return set;
}

function mockSet() {
  const set = makeSet();
  api.listSets.mockResolvedValue([
    {
      id: "set-1",
      source_id: "doc-1",
      source_name: "doors.pdf",
      status: "extracted",
      table_count: 1,
      schedule_document_id: null,
      schedule_version: 0,
      created_at: set.created_at,
    },
  ]);
  api.getSet.mockResolvedValue(set);
  api.listMappings.mockResolvedValue([]);
}
