/**
 * API helpers and React Query hooks for customer offers, mounted at `/api/v1/offers`.
 * Money is a decimal STRING on the wire and stays a string here.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from '@/shared/lib/api';
import type { SalesTax } from '@/shared/lib/salesTaxes';
import type { CompanySchedule, ScheduleRow } from './schedule';

export type OfferStatus = 'draft' | 'sent' | 'accepted' | 'declined' | 'expired' | 'superseded';
export type OfferSection = 'customer' | 'details' | 'items' | 'schedule' | 'texts' | 'layout';
export type StandardTextKind = 'intro' | 'payment_terms' | 'validity' | 'conditions' | 'warranty' | 'closing' | 'legal_notice';
/** `custom` is a block with a title and a place of its own. */
export type TextKind = StandardTextKind | 'custom';

export const TEXT_KINDS: StandardTextKind[] = ['intro', 'payment_terms', 'validity', 'conditions', 'warranty', 'closing', 'legal_notice'];

export interface OfferSummary {
  id: string;
  project_id: string;
  boq_id: string | null;
  number: string;
  revision: string;
  status: OfferStatus;
  customer_name: string;
  currency: string;
  gross: string;
  valid_until: string | null;
  issue_date: string;
}

export interface OfferPack {
  pack_key: string | null;
  pack_name: string;
  currency: string;
  paper: string;
  validity_days: number;
  title: string;
  alternate_title: string | null;
  tax_modes: string[];
  consumer_rule: boolean;
  country?: string;
  [key: string]: unknown;
}

export interface OfferContext {
  project_id: string;
  boq_id: string;
  pack: OfferPack;
  locale: string;
  currency: string;
  client_contact_id: string | null;
  default_validity_days: number;
  default_payment_days: number | null;
  /** The project's own default payment schedule, empty when it follows the company's. */
  default_schedule?: string;
  next_number: string;
  document_languages: string[];
  offers: OfferSummary[];
  permissions: Record<string, boolean>;
}

export interface TextEntry {
  source: 'company' | 'project' | 'offer';
  body: string;
  block_id: string | null;
  resolved?: string;
  /** Own text blocks only, keyed `custom:<id>`. */
  title?: string;
  position?: StandardTextKind;
}

export interface OfferTotals {
  net: string;
  tax_total: string;
  gross: string;
  rounding_gap: string;
  tax_groups: { rate: string; base: string; tax: string; label?: string; code?: string }[];
  not_included: { ordinal: string; description: string; role: string; total: string }[];
}

export interface Offer {
  id: string;
  project_id: string;
  boq_id: string | null;
  group_id: string;
  number: string;
  revision: string;
  status: OfferStatus;
  contact_id: string | null;
  customer_kind: 'private' | 'business';
  customer: Record<string, unknown> & { name?: string };
  site_same_as_billing: boolean;
  locale: string;
  title: string;
  currency: string;
  tax_mode: string;
  tax_rate: string;
  tax_label: string;
  /** Two or more named taxes; empty when the offer charges the single `tax_rate`. */
  tax_components: SalesTax[];
  issue_date: string;
  validity_days: number | null;
  valid_until: string | null;
  payment_days: number | null;
  reference: string;
  markup_presentation: 'spread' | 'lines' | 'section';
  totals: OfferTotals;
  lines: { kind: string; ordinal: string; description: string; role?: string; total?: string }[];
  texts: Record<string, TextEntry>;
  instalments: ScheduleRow[];
  schedule: ScheduleRow[];
  retention_percent: string;
  advance_security: boolean;
  sent_at: string | null;
  contract_id: string | null;
  stale: boolean;
  editable: boolean;
  /** A draft revision of an earlier offer, which can be discarded again. */
  discardable?: boolean;
  /** Draft only: the estimate or the project's tax moved after the draft took it over. */
  boq_changed: boolean;
  tax_changed: boolean;
  project_taxes: SalesTax[];
  /** The market's taxes, when the draft charges something else. */
  market_taxes: SalesTax[];
  updated_at: string;
}

export interface OfferFinding {
  rule_id: string;
  severity: 'error' | 'warning' | 'info';
  message: string;
  element_ref: string | null;
  section: OfferSection;
}

export interface OfferValidation {
  findings: OfferFinding[];
  errors: number;
  warnings: number;
  can_send: boolean;
  first_error: string | null;
}

export type OfferPatch = Partial<
  Pick<
    Offer,
    'number' | 'issue_date' | 'valid_until' | 'validity_days' | 'payment_days' | 'reference' | 'locale' | 'title'
    | 'customer_kind' | 'markup_presentation' | 'site_same_as_billing' | 'retention_percent' | 'advance_security'
  > & { contact_id: string | null; texts: Record<string, Omit<TextEntry, 'resolved'> | null>; instalments: ScheduleRow[]; tax_components: SalesTax[] }
>;

export function useOfferContext(projectId: string | undefined, boqId: string | undefined) {
  return useQuery({
    queryKey: ['offers', 'context', projectId, boqId],
    queryFn: () => apiGet<OfferContext>(`/v1/offers/context?project_id=${projectId}&boq_id=${boqId}`),
    enabled: !!projectId && !!boqId,
  });
}

export function useOffer(id: string | undefined) {
  return useQuery({
    queryKey: ['offers', 'offer', id],
    queryFn: () => apiGet<Offer>(`/v1/offers/${id}`),
    enabled: !!id,
    // Coming back from the estimate or the project settings, a draft has to know what changed there.
    refetchOnMount: 'always',
  });
}

/** One item line with markups folded into its unit price against the same line before markups. */
export interface MarkupPreviewRow {
  ordinal: string;
  description: string;
  unit: string;
  quantity: string;
  role: string;
  unit_rate_before: string;
  unit_rate_after: string;
  total_before: string;
  total_after: string;
  rounding_adjustment: string;
}

export interface MarkupPreview {
  currency: string;
  mode: Offer['markup_presentation'];
  rows: MarkupPreviewRow[];
  markups: { label: string; amount: string }[];
  net_folded: string;
  net_itemised: string;
  totals_match: boolean;
  residual: { ordinal: string; amount: string } | null;
}

/** Both pictures of the markup choice, priced from the current estimate; refetched when the draft changes. */
export function useMarkupPreview(id: string | undefined, version: string | undefined) {
  return useQuery({
    queryKey: ['offers', 'markup-preview', id, version],
    queryFn: () => apiGet<MarkupPreview>(`/v1/offers/${id}/markup-preview`),
    enabled: !!id,
  });
}

export function useOfferValidation(id: string | undefined, version: string | undefined) {
  return useQuery({
    queryKey: ['offers', 'validation', id, version],
    queryFn: () => apiGet<OfferValidation>(`/v1/offers/${id}/validate`),
    enabled: !!id,
  });
}

export function useCreateOffer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { project_id: string; boq_id: string; contact_id?: string | null }) => apiPost<Offer>(`/v1/offers/`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['offers'] }),
  });
}

export function usePatchOffer(id: string) {
  const qc = useQueryClient();
  return useMutation({
    // One save after another: an earlier answer must not arrive last and show an old text.
    scope: { id: `offer-save-${id}` },
    mutationFn: (patch: OfferPatch) => apiPatch<Offer>(`/v1/offers/${id}`, patch),
    onSuccess: (offer) => {
      qc.setQueryData(['offers', 'offer', id], offer);
      void qc.invalidateQueries({ queryKey: ['offers', 'validation', id] });
    },
  });
}

/** Offer lifecycle actions: send, revise, accept, decline. */
export function useOfferAction(id: string, action: 'send' | 'revise' | 'decline' | 'accept') {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body?: { accepted_on?: string; optional_ordinals?: string[]; create_contract?: boolean }) =>
      apiPost<Offer | { offer: Offer; contract_id: string | null; milestones: number }>(`/v1/offers/${id}/${action}`, body ?? {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['offers'] }),
  });
}

/** Deletes a draft revision; the answer is the revision that is current again. */
export function discardRevision(id: string) {
  return apiDelete<Offer>(`/v1/offers/${id}`);
}

export function fetchPreview(id: string, includeImages = true) {
  const query = includeImages ? '' : '?include_images=false';
  return apiGet<{ pdf_base64: string; page_count: number; filename: string }>(`/v1/offers/${id}/preview${query}`);
}

export function numberTaken(number: string, groupId: string) {
  return apiGet<{ number: string; taken: boolean }>(`/v1/offers/number-check?number=${encodeURIComponent(number)}&group_id=${groupId}`);
}

export interface AcceptBody {
  accepted_on?: string;
  optional_ordinals?: string[];
  create_contract?: boolean;
}

export interface AcceptResult {
  offer: Offer;
  contract_id: string | null;
  milestones: number;
  /** Set to the missing permission when the contract could not be created. */
  contract_blocked: string | null;
}

export function useAcceptOffer(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: AcceptBody) => apiPost<AcceptResult>(`/v1/offers/${id}/accept`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['offers'] }),
  });
}

export function useResetOfferText(id: string) {
  const qc = useQueryClient();
  return useMutation({
    scope: { id: `offer-save-${id}` },
    mutationFn: (kind: string) => apiPost<Offer>(`/v1/offers/${id}/texts/${kind}/reset`, {}),
    onSuccess: (offer) => qc.setQueryData(['offers', 'offer', id], offer),
  });
}

/** Take the current estimate or the project's current taxes over into a draft, or keep its own tax. */
export function useRefreshOffer(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { boq?: boolean; taxes?: 'apply' | 'keep' }) => apiPost<Offer>(`/v1/offers/${id}/refresh`, body),
    onSuccess: (offer) => {
      qc.setQueryData(['offers', 'offer', id], offer);
      void qc.invalidateQueries({ queryKey: ['offers', 'validation', id] });
    },
  });
}

/** A change to price without saving it; the server prices it from the current estimate, as it does on saving. */
export interface OfferChange {
  taxes?: 'apply';
  tax_components?: SalesTax[];
  markup_presentation?: Offer['markup_presentation'];
}

export function previewChange(id: string, change: OfferChange) {
  return apiPost<{ current: OfferTotals; changed: OfferTotals }>(`/v1/offers/${id}/change-preview`, change);
}

/** Choose the payment schedule new offers of a project start with; empty follows the company's default. */
export function useProjectSchedule(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => apiPut<{ name: string }>(`/v1/offers/project-schedule`, { project_id: projectId, name }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['offers', 'context', projectId] }),
  });
}

/** Put the default title and texts of the document language back on a draft. */
export function useReloadOfferTexts(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiPost<Offer>(`/v1/offers/${id}/texts/reload`, {}),
    onSuccess: (offer) => {
      qc.setQueryData(['offers', 'offer', id], offer);
      void qc.invalidateQueries({ queryKey: ['offers', 'validation', id] });
    },
  });
}

export interface TextChange {
  kind: string;
  title: string;
  old_title: string;
  new_title: string;
  old_position: string;
  new_position: string;
  old_body: string;
  new_body: string;
  digest: string;
}

/** Library texts that changed after a draft took them over; `kept` were edited on the offer. */
export function useTextChanges(id: string, version: string) {
  return useQuery({
    queryKey: ['offers', 'text-changes', id, version],
    queryFn: () => apiGet<{ changes: TextChange[]; kept: { kind: string; title: string }[] }>(`/v1/offers/${id}/texts/changes`),
    refetchOnMount: 'always',
  });
}

/** Take library texts over, each named with the digest of the wording that was shown. */
export function useApplyTextChanges(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (texts: Record<string, string>) => apiPost<Offer>(`/v1/offers/${id}/texts/changes`, { texts }),
    onSuccess: (offer) => {
      qc.setQueryData(['offers', 'offer', id], offer);
      void qc.invalidateQueries({ queryKey: ['offers', 'validation', id] });
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ['offers', 'text-changes', id] }),
  });
}

export interface OfferDelivery {
  id: string;
  recipient: string;
  subject: string;
  status: 'sending' | 'sent' | 'failed' | 'unconfirmed';
  /** Set for `failed`, already in the reader's language. */
  reason: string;
  requested_at: string;
  finished_at: string | null;
}

export interface OfferEmailDraft {
  /** Whether a mail server is set up at all. */
  configured: boolean;
  /** Why this user may not send at all, in their language; empty when they may. */
  refusal: string;
  to: string;
  subject: string;
  message: string;
  reply_to: string | null;
  filename: string;
  rtl: boolean;
  deliveries: OfferDelivery[];
}

export function useOfferEmail(id: string) {
  return useQuery({
    queryKey: ['offers', 'email', id],
    queryFn: () => apiGet<OfferEmailDraft>(`/v1/offers/${id}/email`),
    refetchOnMount: 'always',
  });
}

export function fetchEmailPreview(id: string, wording: { subject: string; message: string }) {
  return apiPost<{ html: string }>(`/v1/offers/${id}/email/preview`, wording);
}

/** Resolves for a mail the server refused as well: read `delivery.status`. */
export function useSendOfferEmail(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { to: string; subject: string; message: string; issue: boolean; include_images: boolean }) =>
      apiPost<{ offer: Offer; delivery: OfferDelivery }>(`/v1/offers/${id}/email`, body),
    onSettled: () => qc.invalidateQueries({ queryKey: ['offers'] }),
  });
}

/** The placeholders a text may use, as the server whitelists them. */
export const TEXT_PLACEHOLDERS = [
  'offer_number', 'revision', 'issue_date', 'valid_until', 'validity_days', 'payment_days', 'customer_name',
  'project_name', 'site_address', 'net_total', 'gross_total', 'currency', 'retention_percent', 'advance_percent',
] as const;

/** Insert `token` into `text` at the caret, replacing any selection. */
export function insertAt(text: string, start: number, end: number, token: string): { text: string; caret: number } {
  return { text: `${text.slice(0, start)}${token}${text.slice(end)}`, caret: start + token.length };
}

export interface CreatedContact {
  id: string;
  company_name?: string | null;
  first_name?: string | null;
  last_name?: string | null;
}

/** The contacts API body for a customer typed as free text; company suffixes make it a legal entity. */
export function customerPayload(input: { name: string; email: string; country: string }) {
  const isPerson = !/\b(gmbh|ltd|llc|inc|ag|sarl|sas|bv|co)\b/i.test(input.name);
  const [first = '', ...rest] = input.name.trim().split(/\s+/);
  return {
    contact_type: 'client',
    party_kind: isPerson ? 'natural_person' : 'legal_entity',
    ...(isPerson ? { first_name: first, last_name: rest.join(' ') || undefined } : { company_name: input.name.trim() }),
    primary_email: input.email || undefined,
    country_code: input.country || undefined,
  };
}

/** Create the customer in place and optionally make it the project's client. */
export async function createCustomer(input: {
  name: string;
  email: string;
  country: string;
  projectId: string;
  setAsProjectClient: boolean;
}): Promise<CreatedContact> {
  const contact = await apiPost<CreatedContact>('/v1/contacts/', customerPayload(input));
  if (input.setAsProjectClient) await apiPatch(`/v1/projects/${input.projectId}`, { client_id: contact.id });
  return contact;
}

export interface PostalAddress {
  street?: string;
  postcode?: string;
  city?: string;
  state?: string;
  country?: string;
}

/** Write the billing address to the contact, where every other document reads it too. */
export async function saveBillingAddress(contactId: string, address: PostalAddress): Promise<void> {
  await apiPatch(`/v1/contacts/${contactId}`, { billing_address: address });
}

export interface OfferSettings {
  number_pattern: string;
  validity_days: number | null;
  payment_days: number | null;
  markup_presentation: 'spread' | 'lines' | 'section';
  schedule_templates: CompanySchedule[];
  default_schedule: string;
  next_number: string;
}

/** The page envelope every offers list answers with. */
export interface Page<T> {
  items: T[];
  total: number;
  offset: number;
  limit: number;
}

export interface TextBlock {
  id: string;
  scope: 'company' | 'project';
  project_id: string | null;
  kind: TextKind;
  name: string;
  language: string;
  body: string;
  is_default: boolean;
  pack_key: string | null;
  position: StandardTextKind;
}

export function useOfferSettings() {
  return useQuery({ queryKey: ['offers', 'settings'], queryFn: () => apiGet<OfferSettings>(`/v1/offers/settings`) });
}

export function useSaveOfferSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (patch: Partial<Omit<OfferSettings, 'next_number'>>) => apiPatch<OfferSettings>(`/v1/offers/settings`, patch),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['offers'] }),
  });
}

/** The company texts plus this project's overrides; the server caps the library at 1000. */
export async function fetchTextBlocks(projectId?: string, country?: string): Promise<TextBlock[]> {
  const qs = new URLSearchParams();
  if (projectId) qs.set('project_id', projectId);
  if (country) qs.set('country', country);
  qs.set('limit', '1000');
  return (await apiGet<Page<TextBlock>>(`/v1/offers/texts?${qs.toString()}`)).items;
}

export function useTextBlocks(projectId?: string, country?: string) {
  return useQuery({ queryKey: ['offers', 'texts', projectId, country], queryFn: () => fetchTextBlocks(projectId, country) });
}

export function useSaveTextBlock() {
  const qc = useQueryClient();
  return useMutation({
    scope: { id: 'offer-text-library' },
    mutationFn: ({ id, ...body }: Partial<TextBlock> & { id?: string; kind: TextKind }) =>
      id ? apiPatch<TextBlock>(`/v1/offers/texts/${id}`, body) : apiPost<TextBlock>(`/v1/offers/texts`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['offers', 'texts'] }),
  });
}

export function useDeleteTextBlock() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiDelete(`/v1/offers/texts/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['offers', 'texts'] }),
  });
}

export function useRestoreTexts() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (country: string) => apiPost<{ restored: number }>(`/v1/offers/texts/restore?country=${country}`, {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['offers', 'texts'] }),
  });
}

export async function fetchProjectOffers(projectId: string): Promise<OfferSummary[]> {
  return (await apiGet<Page<OfferSummary>>(`/v1/offers/?project_id=${projectId}&limit=500`)).items;
}

export function useProjectOffers(projectId: string | undefined) {
  return useQuery({
    queryKey: ['offers', 'project', projectId],
    queryFn: () => fetchProjectOffers(projectId as string),
    enabled: !!projectId,
  });
}

export interface SignRequestResult {
  session_id: string;
  status: string;
  link: string;
}

export interface ContractValueRow {
  id: string;
  code: string;
  title: string;
  status: string;
  amount: string;
  counted: boolean;
  client_signed: boolean;
}

export interface ContractValue {
  offer_id: string;
  currency: string;
  baseline: string;
  approved_changes: string;
  contract_value: string;
  pending_changes: string;
  change_orders: ContractValueRow[];
  skipped_currency_mismatch: string[];
  baseline_at: string | null;
}

export interface HandoverResult {
  at: string;
  already: boolean;
  schedule_id: string | null;
  activities: number;
  progress_entries: number;
  tasks: number;
  bcf_topic_id: string | null;
  skipped: string[];
}

export function useRequestOfferSignature(id: string) {
  return useMutation({
    mutationFn: () => apiPost<SignRequestResult>(`/v1/offers/${id}/esign`, {}),
  });
}

export function useAcceptSigned(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiPost<Offer>(`/v1/offers/${id}/accept-signed`, { create_contract: false }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['offers'] }),
  });
}

export function useHandover(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiPost<HandoverResult>(`/v1/offers/${id}/handover`, {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['offers'] }),
  });
}

export function useContractValue(projectId: string | undefined, enabled: boolean) {
  return useQuery({
    queryKey: ['offers', 'contract-value', projectId],
    queryFn: () => apiGet<ContractValue>(`/v1/offers/projects/${projectId}/contract-value`),
    enabled: enabled && !!projectId,
  });
}
