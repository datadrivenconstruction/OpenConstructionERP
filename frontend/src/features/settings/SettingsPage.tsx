// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { PackagesSettings } from '@/features/solution_packages/PackagesSettings';
import { ConverterReleaseNotice } from '@/shared/ui/ConverterReleaseNotice';
import { useState, useCallback, useEffect, useMemo, lazy, Suspense } from 'react';
import { Link, useSearchParams, useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { getIntlLocale, fmtFixed } from '@/shared/lib/formatters';
import { TranslationManager } from './TranslationManager';
import { BackupRestore } from './BackupRestore';
import { RegionalSettings } from './RegionalSettings';
import { EInvoiceSettings } from './EInvoiceSettings';
import { DataFeedsSettings } from './DataFeedsSettings';
import { ModulesSettings } from './ModulesSettings';
import { SettingsTeamPanel } from './SettingsTeamPanel';
import { CompanyDocumentsSettings } from './CompanyDocumentsSettings';
import { MarketSettings } from '@/features/market/MarketSettings';
import { WebhookLeads } from './WebhookLeads';
import { McpSettingsPanel } from '@/features/mcp';
import { DesktopServerCard } from './DesktopServerCard';
import { TextSizeSetting } from './TextSizeSetting';
import { AppearanceStyleCard } from './AppearanceStyleCard';
import { TableOptionsCard } from './TableOptionsCard';
import { WorkModesCard } from './WorkModesCard';
import { WorkspaceBrandCard } from './WorkspaceBrandCard';
import { WorkPrefsCard } from './WorkPrefsCard';
import { MenuAppearanceCard } from './MenuAppearanceCard';
import { MenuSizeCard } from './MenuSizeCard';
import { SidebarFooterCard } from './SidebarFooterCard';
import { TopBarCard } from './TopBarCard';
import { FloatingButtonsCard } from './FloatingButtonsCard';
import { LearningTipsCard } from './LearningTipsCard';
import { NotificationChannelsCard } from './NotificationChannelsCard';
import { ChordShortcutsCard } from './ChordShortcutsCard';
import VectorStatusCard from './VectorStatusCard';
import SemanticModelSettings from './SemanticModelSettings';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  Eye,
  EyeOff,
  CheckCircle2,
  XCircle,
  Package,
  Scale,
  AlertCircle,
  ExternalLink,
  Loader2,
  Sun,
  Moon,
  Monitor,
  Clock,
  Pencil,
  Save,
  Lock,
  User,
  Globe,
  Sparkles,
  Plug,
  KeyRound,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Layers,
  ReceiptText,
  LogOut,
  Trash2,
  ChevronRight,
  Wrench,
  LayoutGrid,
  Users,
  ScrollText,
  Building2,
  Boxes,
  Database,
} from 'lucide-react';
import { Card, CardHeader, CardContent, CardFooter, Button, Badge, InfoHint, Skeleton, Breadcrumb, DismissibleInfo, IntroRichText, ConfirmDialog, ModuleGuideButton, CountryFlag } from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { settingsGuide } from './settingsGuide';
import { useTabKeyboardNav } from '@/shared/hooks/useTabKeyboardNav';
import { DashboardLayoutManager } from '@/features/dashboard/DashboardLayoutManager';
import { UpdateInlineNotice } from '@/shared/ui/UpdateChecker';
import { apiGet, apiPatch, apiPost, apiPut, apiDelete } from '@/shared/lib/api';
import { SUPPORTED_LANGUAGES } from '@/app/i18n';
import { sortLanguagesByName } from '@/shared/lib/languageOrder';
import { useAuthStore } from '@/stores/useAuthStore';
import { useThemeStore } from '@/stores/useThemeStore';
import { useToastStore } from '@/stores/useToastStore';
import { ScimPanel } from './ScimPanel';
import { SamlPanel } from './SamlPanel';
import { AvatarEditor } from './AvatarEditor';
import { useViewModeStore } from '@/stores/useViewModeStore';
import {
  aiApi,
  AI_TIMEOUT_MAX_S,
  AI_TIMEOUT_MIN_S,
  type AIProvider,
  type AIConnectionStatus,
  type AILastTest,
  type AISettings,
  type ToolCallingMode,
} from '@/features/ai/api';
import { aiConnectionStatus, safeReturnPath } from '@/features/ai/status';
import { BIMConverterStatusBanner } from '@/features/bim/BIMConverterStatusBanner';
import { converterName, converterVersionLabel } from '@/features/bim/converterText';
import { DataSecurityPanel } from '@/features/data-security';
import { DeleteAccountDialog } from './DeleteAccountDialog';
import { DemoLeftoversPanel } from './DemoLeftoversPanel';
import { ReferenceDataPanel } from './ReferenceDataPanel';
import { invalidateProjectLists } from '@/features/projects/invalidateProjectLists';

// Audit log now lives as a Settings section (moved out of the sidebar admin
// grid). We reuse the exact same page component - lazy-loaded so its filter /
// table code only enters the bundle when an admin actually opens the tab.
const DeveloperTab = lazy(() => import('./DeveloperTab'));
const AuditLogPanel = lazy(() =>
  import('@/features/admin/AuditLogPage').then((m) => ({ default: m.AuditLogPage })),
);

// ── Types ────────────────────────────────────────────────────────────────────

interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  role: string;
  locale: string;
  is_active: boolean;
  avatar_url?: string | null;
  created_at: string;
}

// ── AI Provider definitions ──────────────────────────────────────────────────

interface ProviderInfo {
  id: AIProvider;
  name: string;
  /** Translation key for a name that is a description rather than a brand. */
  nameKey?: string;
  description: string;
  descriptionDefault: string;
  keyPrefix: string;
  docsUrl: string;
  recommended?: boolean;
  region: 'global' | 'china' | 'russia';
}

const AI_PROVIDERS: ProviderInfo[] = [
  // ── Global ──────────────────────────────────────────────────────────
  {
    id: 'anthropic',
    name: 'Anthropic Claude',
    description: 'settings.ai_desc_anthropic',
    descriptionDefault: 'Claude Sonnet / Opus - best for construction estimation and analysis',
    keyPrefix: 'sk-ant-',
    docsUrl: 'https://console.anthropic.com/settings/keys',
    recommended: true,
    region: 'global',
  },
  {
    id: 'openai',
    name: 'OpenAI GPT-4',
    description: 'settings.ai_desc_openai',
    descriptionDefault: 'GPT-4o / o1 - strong general-purpose AI with broad knowledge',
    keyPrefix: 'sk-',
    docsUrl: 'https://platform.openai.com/api-keys',
    region: 'global',
  },
  {
    id: 'gemini',
    name: 'Google Gemini',
    description: 'settings.ai_desc_gemini',
    descriptionDefault: 'Gemini Pro - multimodal AI with Google ecosystem integration',
    keyPrefix: 'AI',
    docsUrl: 'https://aistudio.google.com/app/apikey',
    region: 'global',
  },
  {
    id: 'openrouter',
    name: 'OpenRouter',
    description: 'settings.ai_desc_openrouter',
    descriptionDefault: 'Aggregator - access many AI models through a single API key',
    keyPrefix: 'sk-or-',
    docsUrl: 'https://openrouter.ai/keys',
    region: 'global',
  },
  {
    id: 'mistral',
    name: 'Mistral AI',
    description: 'settings.ai_desc_mistral',
    descriptionDefault: 'Mistral Large - European AI with strong multilingual support',
    keyPrefix: '',
    docsUrl: 'https://console.mistral.ai/api-keys',
    region: 'global',
  },
  {
    id: 'groq',
    name: 'Groq',
    description: 'settings.ai_desc_groq',
    descriptionDefault: 'Ultra-fast inference for Llama and Mixtral models',
    keyPrefix: 'gsk_',
    docsUrl: 'https://console.groq.com/keys',
    region: 'global',
  },
  {
    id: 'deepseek',
    name: 'DeepSeek',
    description: 'settings.ai_desc_deepseek',
    descriptionDefault: 'DeepSeek V3 - cost-effective AI with strong reasoning',
    keyPrefix: 'sk-',
    docsUrl: 'https://platform.deepseek.com/api_keys',
    region: 'global',
  },
  {
    id: 'together',
    name: 'Together AI',
    description: 'settings.ai_desc_together',
    descriptionDefault: 'Open-source model hosting - Llama, Qwen, and more',
    keyPrefix: '',
    docsUrl: 'https://api.together.ai/settings/api-keys',
    region: 'global',
  },
  {
    id: 'fireworks',
    name: 'Fireworks AI',
    description: 'settings.ai_desc_fireworks',
    descriptionDefault: 'Fast inference platform for open-source and fine-tuned models',
    keyPrefix: '',
    docsUrl: 'https://fireworks.ai/account/api-keys',
    region: 'global',
  },
  {
    id: 'perplexity',
    name: 'Perplexity',
    description: 'settings.ai_desc_perplexity',
    descriptionDefault: 'AI with real-time internet search and citation support',
    keyPrefix: 'pplx-',
    docsUrl: 'https://www.perplexity.ai/settings/api',
    region: 'global',
  },
  {
    id: 'cohere',
    name: 'Cohere',
    description: 'settings.ai_desc_cohere',
    descriptionDefault: 'Enterprise AI for RAG, search, and text generation',
    keyPrefix: '',
    docsUrl: 'https://dashboard.cohere.com/api-keys',
    region: 'global',
  },
  {
    id: 'ai21',
    name: 'AI21 Labs (Jamba)',
    description: 'settings.ai_desc_ai21',
    descriptionDefault: 'Jamba - efficient large language model for enterprise use',
    keyPrefix: '',
    docsUrl: 'https://studio.ai21.com/account/api-key',
    region: 'global',
  },
  {
    id: 'xai',
    name: 'xAI (Grok)',
    description: 'settings.ai_desc_xai',
    descriptionDefault: 'Grok - AI model with real-time knowledge',
    keyPrefix: 'xai-',
    docsUrl: 'https://console.x.ai/',
    region: 'global',
  },
  {
    id: 'zhipu',
    name: 'Zhipu AI (GLM)',
    description: 'settings.ai_desc_zhipu',
    descriptionDefault: 'GLM-4 - leading Chinese AI model for enterprise applications',
    keyPrefix: '',
    docsUrl: 'https://open.bigmodel.cn/usercenter/apikeys',
    region: 'global',
  },
  {
    id: 'yandex',
    name: 'Yandex GPT',
    description: 'settings.ai_desc_yandex',
    descriptionDefault: 'YandexGPT - multilingual AI model with strong language understanding',
    keyPrefix: '',
    docsUrl: 'https://console.yandex.cloud/folders',
    region: 'global',
  },
  {
    id: 'baidu',
    name: 'Baidu (ERNIE Bot)',
    description: 'settings.ai_desc_baidu',
    descriptionDefault: 'ERNIE Bot - Baidu AI for Chinese language and enterprise tasks',
    keyPrefix: '',
    docsUrl: 'https://console.bce.baidu.com/qianfan/ais/console/applicationConsole/application',
    region: 'global',
  },
  { id: 'ollama', region: 'global', name: 'Ollama (Local)',
    nameKey: 'settings.ai_name_ollama',
    keyPrefix: '', docsUrl: 'https://ollama.ai/', description: 'settings.ai_desc_ollama',
    descriptionDefault: 'Ollama - run local LLMs via OpenAI-compatible API. No API key required.' },
  { id: 'kimi', region: 'global', name: 'Kimi (Moonshot AI)', keyPrefix: 'sk-',
    docsUrl: 'https://platform.moonshot.cn/console/api-keys', description: 'settings.ai_desc_kimi',
    descriptionDefault: 'Kimi 2.6 - Moonshot AI with strong reasoning and long context for construction documents.' },
  // The generic OpenAI-compatible endpoint (issue #499). Its id stays 'vllm'
  // so saved settings keep working; the servers it fits are named only in
  // the description.
  { id: 'vllm', region: 'global', name: 'OpenAI-compatible endpoint',
    nameKey: 'settings.ai_name_openai_compatible',
    keyPrefix: '', docsUrl: 'https://docs.vllm.ai/', description: 'settings.ai_desc_vllm',
    descriptionDefault: 'Any server or gateway that speaks the OpenAI chat API, such as vLLM or an Ollama-style server. Base URL, optional key and model name.' },
];

// Self-hosted endpoints: a server URL of their own, and a tool calling mode.
const SELF_HOSTED_PROVIDERS: AIProvider[] = ['ollama', 'vllm'];

// ── Helpers ──────────────────────────────────────────────────────────────────

function maskApiKey(key: string | null | undefined): string {
  if (!key) return '';
  if (key.length <= 8) return '•'.repeat(key.length);
  return key.slice(0, 8) + '•'.repeat(Math.min(key.length - 8, 24));
}

function isKeySetForProvider(settings: AISettings | undefined, provider: AIProvider): boolean {
  if (!settings) return false;
  const key = `${provider}_api_key_set` as keyof AISettings;
  return !!settings[key];
}

function StatusIndicator({ status, lastTested }: { status: AIConnectionStatus; lastTested: string | null }) {
  const { t } = useTranslation();
  const formatTimeAgo = useFormatTimeAgo();

  switch (status) {
    case 'connected':
      return (
        <div className="flex items-center gap-2 text-sm">
          <CheckCircle2 size={16} className="text-semantic-success" />
          <span className="text-semantic-success font-medium">
            {t('settings.ai_connected', { defaultValue: 'Connected' })}
          </span>
          {lastTested && (
            <span className="text-content-tertiary text-xs">
              {t('settings.ai_last_tested', {
                defaultValue: '(last tested: {{time}})',
                time: formatTimeAgo(lastTested),
              })}
            </span>
          )}
        </div>
      );
    case 'configured':
      return (
        <div className="flex items-center gap-2 text-sm">
          <AlertCircle size={16} className="text-semantic-info" />
          <span className="text-content-secondary">
            {t('settings.ai_key_saved_untested', { defaultValue: 'Key saved, not tested yet' })}
          </span>
        </div>
      );
    case 'error':
      return (
        <div className="flex items-center gap-2 text-sm">
          <XCircle size={16} className="text-semantic-error" />
          <span className="text-semantic-error font-medium">
            {t('settings.ai_error', { defaultValue: 'Connection error' })}
          </span>
        </div>
      );
    case 'not_configured':
    default:
      return (
        <div className="flex items-center gap-2 text-sm">
          <AlertCircle size={16} className="text-content-tertiary" />
          <span className="text-content-tertiary">
            {t('settings.ai_not_configured', { defaultValue: 'Not configured' })}
          </span>
        </div>
      );
  }
}

function useFormatTimeAgo() {
  const { t } = useTranslation();
  return (dateStr: string): string => {
    const diff = Date.now() - new Date(dateStr).getTime();
    const mins = Math.floor(diff / 60000);
    if (mins < 1) return t('settings.time_just_now', { defaultValue: 'just now' });
    if (mins < 60) return t('settings.time_minutes_ago', { defaultValue: '{{count}}m ago', count: mins });
    const hours = Math.floor(mins / 60);
    if (hours < 24) return t('settings.time_hours_ago', { defaultValue: '{{count}}h ago', count: hours });
    const days = Math.floor(hours / 24);
    return t('settings.time_days_ago', { defaultValue: '{{count}}d ago', count: days });
  };
}

// ── AI Configuration Card ────────────────────────────────────────────────────

export function AIConfigurationCard() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  // State
  const [selectedProvider, setSelectedProvider] = useState<AIProvider>('anthropic');
  const [apiKeyInput, setApiKeyInput] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [hasUnsavedKey, setHasUnsavedKey] = useState(false);
  // Per-provider model-id override. Empty string = use the platform default.
  const [modelInput, setModelInput] = useState('');
  const [modelTouched, setModelTouched] = useState(false);
  // Endpoint field shown only for the self-hosted runtimes; the *Touched flag
  // tracks whether the user edited it so we know to persist it.
  const [baseUrlInput, setBaseUrlInput] = useState<string>('');
  const [baseUrlTouched, setBaseUrlTouched] = useState<boolean>(false);
  // Tool calling mode of a self-hosted endpoint; '' means the server default.
  const [toolModeInput, setToolModeInput] = useState<ToolCallingMode | ''>('');
  const [toolModeTouched, setToolModeTouched] = useState(false);
  // Per-provider timeout in seconds as typed; '' means the default.
  const [timeoutInput, setTimeoutInput] = useState('');
  const [timeoutTouched, setTimeoutTouched] = useState(false);

  // Set when another page sent the person here to set up AI (the design editor).
  const [searchParams] = useSearchParams();
  const returnTo = safeReturnPath(searchParams.get('return'));

  // Fetch current settings
  const { data: settings } = useQuery({
    queryKey: ['ai-settings'],
    queryFn: aiApi.getSettings,
    retry: false,
  });

  // Sync provider selection from preferred_model when settings are loaded
  useEffect(() => {
    if (settings?.preferred_model) {
      const model = settings.preferred_model;
      const providerMap: Record<string, AIProvider> = {
        anthropic: 'anthropic', claude: 'anthropic',
        openai: 'openai', gpt: 'openai',
        gemini: 'gemini', google: 'gemini',
        openrouter: 'openrouter',
        mistral: 'mistral',
        groq: 'groq',
        deepseek: 'deepseek',
        together: 'together',
        fireworks: 'fireworks',
        perplexity: 'perplexity',
        cohere: 'cohere',
        ai21: 'ai21', jamba: 'ai21',
        xai: 'xai', grok: 'xai',
        zhipu: 'zhipu', glm: 'zhipu',
        baidu: 'baidu', ernie: 'baidu',
        yandex: 'yandex', ollama: 'ollama',
        vllm: 'vllm', kimi: 'kimi', moonshot: 'kimi',
      };
      const matched = Object.entries(providerMap).find(([key]) => model.includes(key));
      if (matched) setSelectedProvider(matched[1]);
    } else if (settings?.provider) {
      setSelectedProvider(settings.provider);
    }
  }, [settings?.preferred_model, settings?.provider]);

  // Reflect the saved model override for the selected provider. When the
  // user has not overridden it, leave the field blank and show the platform
  // default as the placeholder so it stays current automatically.
  useEffect(() => {
    setModelInput(settings?.model_overrides?.[selectedProvider] ?? '');
    setModelTouched(false);
  }, [selectedProvider, settings?.model_overrides]);

  // Load the stored endpoint into the field when a self-hosted runtime is
  // picked; any other provider leaves the field empty.
  const ollamaUrl = settings?.ollama_base_url;
  const vllmUrl = settings?.vllm_base_url;
  useEffect(
    function syncSavedEndpoint() {
      const savedByProvider: Partial<Record<AIProvider, string | null | undefined>> = {
        ollama: ollamaUrl,
        vllm: vllmUrl,
      };
      setBaseUrlInput(savedByProvider[selectedProvider] ?? '');
      setBaseUrlTouched(false); // freshly loaded value is not a user edit
    },
    [selectedProvider, ollamaUrl, vllmUrl],
  );
  // Load the saved tool calling mode and timeout of the selected provider.
  const savedToolModes = settings?.tool_calling;
  const savedTimeouts = settings?.timeouts;
  useEffect(
    function syncSavedEndpointOptions() {
      setToolModeInput(savedToolModes?.[selectedProvider] ?? '');
      setToolModeTouched(false);
      const savedTimeout = savedTimeouts?.[selectedProvider];
      setTimeoutInput(savedTimeout ? String(savedTimeout) : '');
      setTimeoutTouched(false);
    },
    [selectedProvider, savedToolModes, savedTimeouts],
  );
  // Derived values for the currently selected provider.
  const defaultModel = settings?.default_models?.[selectedProvider] ?? '';
  const hasKeySet = isKeySetForProvider(settings, selectedProvider);
  const isSelfHosted = SELF_HOSTED_PROVIDERS.includes(selectedProvider);
  const { data: providerModels } = useQuery({
    queryKey: ['ai-models', selectedProvider, hasKeySet],
    queryFn: () => aiApi.listModels(selectedProvider),
    enabled: !isSelfHosted && (hasKeySet || selectedProvider === 'openrouter'),
    staleTime: 10 * 60_000,
    retry: false,
  });
  const lastTest = settings?.metadata_?.last_test as AILastTest | undefined;
  const savedBaseUrl = selectedProvider === 'ollama' ? settings?.ollama_base_url : selectedProvider === 'vllm' ? settings?.vllm_base_url : null;
  const connectionStatus = aiConnectionStatus({
    provider: selectedProvider, lastTest, hasKey: hasKeySet, selfHosted: isSelfHosted, baseUrl: savedBaseUrl,
  });
  // Ollama authenticates by server URL alone, so its key input is hidden and
  // no key is ever sent for it (issue #244: a key the schema does not know is
  // dropped and looks like it vanished). The OpenAI-compatible endpoint takes
  // an optional key (issue #499).
  const isKeyless = selectedProvider === 'ollama';
  const keyIsOptional = selectedProvider === 'vllm';
  // A usable base URL exists when the user typed one or one is already stored.
  const hasBaseUrl = Boolean(baseUrlInput.trim()) || baseUrlTouched;
  // A blank timeout means the default; anything else must be whole seconds in range.
  const timeoutSeconds = timeoutInput.trim() === '' ? null : Number(timeoutInput.trim());
  const timeoutInvalid =
    timeoutSeconds !== null &&
    (!Number.isInteger(timeoutSeconds) || timeoutSeconds < AI_TIMEOUT_MIN_S || timeoutSeconds > AI_TIMEOUT_MAX_S);
  const hasUnsavedOptions = toolModeTouched || timeoutTouched;
  const toolModeLabel = (mode: ToolCallingMode): string =>
    mode === 'auto'
      ? t('settings.ai_tool_calling_auto', { defaultValue: 'Auto: try, fall back if refused' })
      : mode === 'on'
        ? t('settings.ai_tool_calling_on', { defaultValue: 'On' })
        : t('settings.ai_tool_calling_off', { defaultValue: 'Off' });

  // What Save (and Test, which saves first) sends for the selected provider,
  // or null when nothing on the card was edited.
  const buildPendingUpdate = (): Record<string, unknown> | null => {
    const update: Record<string, unknown> = { preferred_model: selectedProvider };
    let changed = false;
    // An emptied optional key is sent as '' so the stored one is cleared.
    if (!isKeyless && hasUnsavedKey && (apiKeyInput.trim() || keyIsOptional)) {
      update[`${selectedProvider}_api_key`] = apiKeyInput.trim();
      changed = true;
    }
    if (modelTouched) {
      // Blank string clears the override (server falls back to default).
      update.model_overrides = { [selectedProvider]: modelInput.trim() };
      changed = true;
    }
    if (baseUrlTouched) {
      update[`${selectedProvider}_base_url`] = baseUrlInput.trim() || null;
      changed = true;
    }
    if (toolModeTouched) {
      update.tool_calling = { [selectedProvider]: toolModeInput };
      changed = true;
    }
    if (timeoutTouched) {
      update.timeouts = { [selectedProvider]: timeoutSeconds };
      changed = true;
    }
    return changed ? update : null;
  };

  // Test connection mutation — auto-saves unsaved key / model before testing
  // so the test exercises the exact provider + model id the real estimate
  // calls will use (this is what surfaces stale-model failures early).
  const testMutation = useMutation({
    mutationFn: async () => {
      const update = buildPendingUpdate();
      if (update) {
        await aiApi.updateSettings(update as Parameters<typeof aiApi.updateSettings>[0]);
      }
      return aiApi.testConnection(selectedProvider);
    },
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: ['ai-settings'] });
      if (hasUnsavedKey) {
        setApiKeyInput('');
        setHasUnsavedKey(false);
        setShowKey(false);
      }
      setModelTouched(false); setBaseUrlTouched(false);
      setToolModeTouched(false); setTimeoutTouched(false);
      // Same broadcast as the Save handler - the test path can also save.
      try {
        window.dispatchEvent(new CustomEvent('oe:ai-settings-updated'));
      } catch {
        /* non-fatal */
      }
      if (result.success) {
        const parts: string[] = [];
        if (result.model) {
          parts.push(
            t('settings.ai_test_model', {
              defaultValue: 'Model: {{model}}',
              model: result.model,
            }),
          );
        }
        if (result.reply) {
          parts.push(t('settings.ai_test_reply', { defaultValue: 'Reply: {{reply}}', reply: result.reply }));
        }
        if (result.latency_ms) {
          parts.push(
            t('settings.ai_test_latency', {
              defaultValue: 'Response time: {{ms}}ms',
              ms: result.latency_ms,
            }),
          );
        }
        addToast({
          type: 'success',
          title: t('settings.ai_test_success', { defaultValue: 'Connection successful' }),
          message: parts.length ? parts.join(' · ') : undefined,
        });
      } else {
        addToast({
          type: 'error',
          title: t('settings.ai_test_failed', { defaultValue: 'Connection failed' }),
          // Surface the provider's actual error (e.g. "model not found —
          // change the model name in Settings > AI") so the user can act.
          message: result.message,
        });
      }
    },
    onError: (err: Error) => {
      addToast({
        type: 'error',
        title: t('settings.ai_test_error', { defaultValue: 'Test failed' }),
        message: err.message,
      });
    },
  });

  // Save settings mutation
  const saveMutation = useMutation({
    mutationFn: () => {
      const update = buildPendingUpdate() ?? { preferred_model: selectedProvider };
      return aiApi.updateSettings(update as Parameters<typeof aiApi.updateSettings>[0]);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['ai-settings'] });
      setApiKeyInput('');
      setHasUnsavedKey(false);
      setShowKey(false);
      setModelTouched(false); setBaseUrlTouched(false);
      setToolModeTouched(false); setTimeoutTouched(false);
      addToast({
        type: 'success',
        title: t('settings.ai_saved', { defaultValue: 'AI settings saved' }),
      });
      // Let the floating chat (and any other panels probing AI status)
      // refresh themselves immediately instead of waiting for the next
      // re-mount.
      try {
        window.dispatchEvent(new CustomEvent('oe:ai-settings-updated'));
      } catch {
        /* CustomEvent unavailable in IE — non-fatal. */
      }
    },
    onError: (err: Error) => {
      addToast({
        type: 'error',
        title: t('settings.ai_save_error', { defaultValue: 'Failed to save settings' }),
        message: err.message,
      });
    },
  });

  const handleProviderChange = useCallback((provider: AIProvider) => {
    setSelectedProvider(provider);
    setBaseUrlInput('');
    setBaseUrlTouched(false);
    setApiKeyInput('');
    setHasUnsavedKey(false);
    setShowKey(false);
    aiApi.updateSettings({ preferred_model: provider }).then(() => {
      queryClient.invalidateQueries({ queryKey: ['ai-settings'] });
    }).catch(() => { /* ignore — will save on next explicit Save */ });
  }, [queryClient]);

  const handleKeyChange = useCallback((value: string) => {
    setApiKeyInput(value);
    setHasUnsavedKey(true);
  }, []);

  const displayValue = hasUnsavedKey
    ? showKey
      ? apiKeyInput
      : apiKeyInput
        ? maskApiKey(apiKeyInput)
        : ''
    : hasKeySet
      ? 'sk-••••••••••••••••'
      : '';

  // Shared utility-class strings for the endpoint field, hoisted so the markup
  // below stays readable. Values are the exact class lists Tailwind emits.
  const baseUrlLabelClass = 'oe-label';
  const baseUrlInputClass =
    'oe-input oe-input-lg font-mono';
  const baseUrlHintClass = 'mt-1.5 text-xs text-content-tertiary';

  return (
    <Card className="lg:col-span-2">
      <CardHeader
        title={t('settings.ai_title', { defaultValue: 'AI Configuration' })}
        subtitle={t('settings.ai_subtitle', {
          defaultValue: 'Choose your AI provider for estimation and analysis',
        })}
        action={
          hasUnsavedKey || modelTouched || baseUrlTouched || hasUnsavedOptions ? (
            <Badge variant="warning" size="sm" dot>
              {t('settings.ai_unsaved_changes', { defaultValue: 'Unsaved changes' })}
            </Badge>
          ) : undefined
        }
      />
      <CardContent>
        <div className="space-y-6">
          {/* Provider selection */}
          <div>
            <label className="oe-label">
              {t('settings.ai_provider', { defaultValue: 'AI Provider' })}
            </label>
            <p className="text-xs text-content-tertiary mb-3">
              {t('settings.ai_provider_help', { defaultValue: 'Pick the LLM provider whose API key you have. Recommended: Anthropic Claude.' })}
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3">
              {AI_PROVIDERS.map((provider) => {
                const isSelected = selectedProvider === provider.id;
                const hasKey = isKeySetForProvider(settings, provider.id);
                const providerName = provider.nameKey
                  ? t(provider.nameKey, { defaultValue: provider.name })
                  : provider.name;

                return (
                  <button
                    key={provider.id}
                    type="button"
                    onClick={() => handleProviderChange(provider.id)}
                    aria-pressed={isSelected}
                    aria-label={`${providerName}${isSelected ? ` (${t('settings.ai_selected', { defaultValue: 'selected' })})` : ''}`}
                    className={`relative flex flex-col items-start gap-1 rounded-xl px-4 py-3 text-left transition-all duration-normal ease-oe ${
                      isSelected
                        ? 'bg-oe-blue-subtle border-2 border-oe-blue ring-2 ring-oe-blue/10'
                        : 'border-2 border-border-light hover:bg-surface-secondary hover:border-border'
                    }`}
                  >
                    {provider.recommended && (
                      <Badge variant="blue" size="sm" className="absolute -top-2.5 right-2 z-10">
                        {t('settings.ai_recommended', { defaultValue: 'Recommended' })}
                      </Badge>
                    )}
                    <div className="flex items-center gap-2">
                      <div
                        className={`h-3.5 w-3.5 rounded-full border-2 transition-colors duration-fast ${
                          isSelected ? 'border-oe-blue bg-oe-blue' : 'border-content-tertiary bg-transparent'
                        }`}
                      >
                        {isSelected && (
                          <div className="flex h-full w-full items-center justify-center">
                            <div className="h-1.5 w-1.5 rounded-full bg-white" />
                          </div>
                        )}
                      </div>
                      <span
                        className={`text-sm font-semibold ${
                          isSelected ? 'text-oe-blue' : 'text-content-primary'
                        }`}
                      >
                        {providerName}
                      </span>
                    </div>
                    <p className="text-xs text-content-secondary pl-5.5 leading-relaxed">
                      {t(provider.description, { defaultValue: provider.descriptionDefault })}
                    </p>
                    {hasKey && (
                      <Badge variant="success" size="sm" className="mt-1 ml-5.5">
                        {t('settings.ai_key_set', { defaultValue: 'Key configured' })}
                      </Badge>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* API Key input - hidden for Ollama, which authenticates via the
              Server URL field below instead; optional for the
              OpenAI-compatible endpoint. */}
          {!isKeyless && (
          <div>
            <div className="flex items-center justify-between mb-1.5">
              <label htmlFor="ai-api-key" className="oe-label">
                {keyIsOptional
                  ? t('settings.ai_key_optional_label', { defaultValue: 'API key (optional)' })
                  : t('settings.ai_api_key', { defaultValue: 'API Key' })}
              </label>
              {!keyIsOptional && (
              <a
                href={AI_PROVIDERS.find((p) => p.id === selectedProvider)?.docsUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center gap-1 text-xs text-oe-blue hover:underline"
              >
                {t('settings.ai_get_key', { defaultValue: 'Get an API key' })}
                <ExternalLink size={12} />
              </a>
              )}
            </div>
            <div className="relative group">
              <input
                id="ai-api-key"
                type={showKey && hasUnsavedKey ? 'text' : 'password'}
                value={hasUnsavedKey ? apiKeyInput : displayValue}
                onChange={(e) => handleKeyChange(e.target.value)}
                placeholder={
                  hasKeySet
                    ? t('settings.ai_key_placeholder_existing', {
                        defaultValue: 'Enter new key to replace existing...',
                      })
                    : t('settings.ai_key_placeholder', {
                        defaultValue: `Paste your ${AI_PROVIDERS.find((p) => p.id === selectedProvider)?.keyPrefix || ''}... key here`,
                      })
                }
                className="oe-input oe-input-lg pr-20 font-mono"
              />
              <button
                type="button"
                onClick={() => setShowKey(!showKey)}
                aria-label={showKey ? t('settings.hide_key', { defaultValue: 'Hide' }) : t('settings.show_key', { defaultValue: 'Show' })}
                className="absolute inset-y-0 right-0 flex items-center px-3 text-content-tertiary hover:text-content-primary transition-colors duration-fast"
                tabIndex={-1}
              >
                {showKey ? <EyeOff size={16} /> : <Eye size={16} />}
                <span className="ml-1 text-xs">{showKey ? t('settings.hide_key', { defaultValue: 'Hide' }) : t('settings.show_key', { defaultValue: 'Show' })}</span>
              </button>
            </div>
            <p className="mt-1.5 text-xs text-content-tertiary">
              {keyIsOptional
                ? t('settings.ai_key_optional_hint', {
                    defaultValue:
                      'Only needed when your endpoint asks for a bearer token. It is encrypted and stored securely. Clear the field and save to remove it.',
                  })
                : t('settings.ai_key_hint_provider', {
                    defaultValue:
                      'Your key is stored encrypted on your server. When you use an AI feature, the text of that request goes to this provider and its own terms apply.',
                  })}
            </p>
            {selectedProvider === 'openrouter' && (
              <p className="mt-1 text-xs text-content-tertiary">
                {t('settings.ai_openrouter_attribution', {
                  defaultValue:
                    'Requests to OpenRouter carry a header that attributes the usage to this application. Your key, your account and the OpenRouter terms still apply.',
                })}
              </p>
            )}
          </div>
          )}

          {/* The endpoint input only appears for self-hosted runtimes. */}
          {isSelfHosted ? (
            <div><label htmlFor="ai-base-url" className={baseUrlLabelClass}>{
                t('settings.ai_base_url', { defaultValue: 'Server URL' })
              }</label>
              {isKeyless ? (
              <p className="mb-1.5 text-xs text-content-tertiary">{
                t('settings.ai_keyless_hint', {
                  defaultValue: 'No API key needed - this provider runs locally. Just enter the server address below.',
                })
              }</p>
              ) : null}
              <input id="ai-base-url" type="text" autoComplete="off" spellCheck={false}
                value={baseUrlInput} className={baseUrlInputClass}
                placeholder={selectedProvider === 'vllm' ? 'http://localhost:8001' : 'http://localhost:11434'}
                onChange={(event) => {
                  setBaseUrlInput(event.currentTarget.value);
                  setBaseUrlTouched(true); // mark the field as user-edited
                }} />
              <p className={baseUrlHintClass}>{
                t('settings.ai_base_url_hint', {
                  defaultValue: 'Enter the server address including port, or the API root of a gateway ' +
                    '(for example https://gateway.example/v1). The /chat/completions path is completed automatically.',
                })
              }</p></div>
          ) : null}

          {/* Tool calling, self-hosted endpoints only: whether the assistant
              offers this server its tools for reading project data. */}
          {isSelfHosted ? (
            <div>
              <label htmlFor="ai-tool-calling" className={baseUrlLabelClass}>
                {t('settings.ai_tool_calling', { defaultValue: 'Tool calling' })}
              </label>
              <select
                id="ai-tool-calling"
                value={toolModeInput}
                onChange={(event) => {
                  setToolModeInput(event.currentTarget.value as ToolCallingMode | '');
                  setToolModeTouched(true);
                }}
                className="oe-select oe-input-lg"
              >
                <option value="">
                  {t('settings.ai_tool_calling_default', {
                    defaultValue: 'Server default ({{mode}})',
                    mode: toolModeLabel(settings?.tool_calling_defaults?.[selectedProvider] ?? 'off'),
                  })}
                </option>
                <option value="auto">{toolModeLabel('auto')}</option>
                <option value="on">{toolModeLabel('on')}</option>
                <option value="off">{toolModeLabel('off')}</option>
              </select>
              <p className={baseUrlHintClass}>
                {t('settings.ai_tool_calling_hint', {
                  defaultValue:
                    'With tool calling the assistant can read your projects through this server. Auto tries it and falls back to plain answers if the server refuses; turn it on only if the server and model support OpenAI tool calls.',
                })}
              </p>
            </div>
          ) : null}

          {/* Per-provider timeout. */}
          <div>
            <label htmlFor="ai-timeout" className={baseUrlLabelClass}>
              {t('settings.ai_timeout_label', { defaultValue: 'Timeout (seconds)' })}
            </label>
            <input
              id="ai-timeout"
              type="number"
              inputMode="numeric"
              min={AI_TIMEOUT_MIN_S}
              max={AI_TIMEOUT_MAX_S}
              step={1}
              value={timeoutInput}
              aria-invalid={timeoutInvalid || undefined}
              placeholder={t('settings.ai_timeout_placeholder', {
                defaultValue: 'Default: {{seconds}}',
                seconds: settings?.default_timeout_seconds ?? 240,
              })}
              onChange={(event) => {
                setTimeoutInput(event.currentTarget.value);
                setTimeoutTouched(true);
              }}
              className={baseUrlInputClass}
            />
            {timeoutInvalid ? (
              <p className="mt-1.5 text-xs text-semantic-error" role="alert">
                {t('settings.ai_timeout_range_error', {
                  defaultValue: 'Enter whole seconds between {{min}} and {{max}}, or leave it blank for the default.',
                  min: AI_TIMEOUT_MIN_S,
                  max: AI_TIMEOUT_MAX_S,
                })}
              </p>
            ) : null}
            <p className={baseUrlHintClass}>
              {t('settings.ai_timeout_hint', {
                defaultValue:
                  'How long to wait for this provider to answer, {{min}} to {{max}} seconds. The assistant chat waits this long. ' +
                  'Requests outside the chat are still cut at 5 minutes by the app, and at 2 minutes by the default nginx config ' +
                  'of the deployment with a separate web server.',
                min: AI_TIMEOUT_MIN_S,
                max: AI_TIMEOUT_MAX_S,
              })}
            </p>
          </div>
          {/* Model name override — lets users track provider model
              renames/retirements without waiting for an app update. */}
          <div>
            <label
              htmlFor="ai-model-name"
              className="oe-label"
            >
              {t('settings.ai_model_name', { defaultValue: 'Model name' })}
            </label>
            <input
              id="ai-model-name"
              type="text"
              value={modelInput}
              onChange={(e) => {
                setModelInput(e.target.value);
                setModelTouched(true);
              }}
              placeholder={
                defaultModel
                  ? t('settings.ai_model_placeholder', {
                      defaultValue: 'Default: {{model}}',
                      model: defaultModel,
                    })
                  : t('settings.ai_model_placeholder_generic', {
                      defaultValue: 'Leave blank to use the provider default',
                    })
              }
              spellCheck={false}
              autoComplete="off"
              list={providerModels?.models.length ? 'ai-model-choices' : undefined}
              className="oe-input oe-input-lg font-mono"
            />
            {providerModels?.models.length ? (
              <datalist id="ai-model-choices" data-testid="ai-model-choices">
                {providerModels.models.map((m) => <option key={m} value={m} />)}
              </datalist>
            ) : null}
            <p className="mt-1.5 text-xs text-content-tertiary">
              {t('settings.ai_model_hint', {
                defaultValue:
                  'AI providers rename and retire models over time. If a connection fails with a "model not found" error, set the exact current model id here (e.g. gemini-2.5-flash, anthropic/claude-sonnet-5.5). Leave blank to use the recommended default.',
              })}
            </p>
          </div>

          {/* Status */}
          <div className="rounded-lg bg-surface-secondary/50 px-4 py-3">
            <StatusIndicator
              status={connectionStatus}
              lastTested={lastTest?.provider === selectedProvider ? lastTest.at : null}
            />
          </div>
        </div>
      </CardContent>

      <CardFooter>
        {returnTo && (
          <Link to={returnTo} data-testid="ai-settings-return" className="me-auto text-sm text-oe-blue-text underline">
            {t('settings.ai_return', { defaultValue: 'Back to where you came from' })}
          </Link>
        )}
        <Button
          variant="secondary"
          onClick={() => testMutation.mutate()}
          disabled={
            testMutation.isPending ||
            timeoutInvalid ||
            // Self-hosted endpoints test against a server URL (typed or stored);
            // keyed providers need a stored or freshly entered API key.
            (isSelfHosted ? !hasBaseUrl : !hasKeySet && !hasUnsavedKey)
          }
          title={
            baseUrlTouched || modelTouched || hasUnsavedKey || hasUnsavedOptions
              ? t('settings.ai_test_save_hint', {
                  defaultValue: 'Save changes and test connection',
                })
              : t('settings.ai_test', { defaultValue: 'Test Connection' })
          }
          icon={
            testMutation.isPending ? (
              <Loader2 size={14} className="animate-spin" />
            ) : undefined
          }
        >
          {testMutation.isPending
            ? t('settings.ai_testing', { defaultValue: 'Testing...' })
            : t('settings.ai_test', { defaultValue: 'Test Connection' })}
        </Button>
        <Button
          variant="primary"
          onClick={() => saveMutation.mutate()}
          disabled={
            saveMutation.isPending ||
            timeoutInvalid ||
            // Self-hosted endpoints can save once a server URL is present
            // (typed or stored) so users are not blocked by a key field they
            // do not need. Keyed providers keep the prior unsaved-changes gate.
            (isSelfHosted
              ? !hasBaseUrl && !hasUnsavedOptions && selectedProvider === settings?.provider
              : !(hasUnsavedKey || modelTouched || baseUrlTouched || hasUnsavedOptions) &&
                selectedProvider === settings?.provider)
          }
          loading={saveMutation.isPending}
        >
          {t('settings.ai_save_btn', { defaultValue: 'Save Settings' })}
        </Button>
      </CardFooter>
    </Card>
  );
}

// ── Appearance Card ─────────────────────────────────────────────────────────

const THEME_OPTIONS = [
  { value: 'light' as const, icon: Sun, labelKey: 'settings.theme_light', defaultLabel: 'Light' },
  { value: 'dark' as const, icon: Moon, labelKey: 'settings.theme_dark', defaultLabel: 'Dark' },
  { value: 'system' as const, icon: Monitor, labelKey: 'settings.theme_system', defaultLabel: 'System' },
  { value: 'schedule' as const, icon: Clock, labelKey: 'settings.theme_schedule', defaultLabel: 'By time of day' },
];

const HOURS = Array.from({ length: 24 }, (_, h) => h);

/** Hours of the dark window for the time-of-day theme. */
function ThemeScheduleSetting() {
  const { t, i18n } = useTranslation();
  const schedule = useThemeStore((s) => s.schedule);
  const setSchedule = useThemeStore((s) => s.setSchedule);
  const hourLabel = (h: number) =>
    new Date(2000, 0, 1, h).toLocaleTimeString(i18n.language, { hour: '2-digit', minute: '2-digit' });
  const select = (key: 'darkFrom' | 'darkTo', label: string) => (
    <label className="flex items-center gap-2 text-sm text-content-secondary">
      {label}
      <select
        value={schedule[key]}
        onChange={(e) => setSchedule({ ...schedule, [key]: Number(e.target.value) })}
        className="oe-select"
      >
        {HOURS.map((h) => (
          <option key={h} value={h}>
            {hourLabel(h)}
          </option>
        ))}
      </select>
    </label>
  );
  return (
    <div className="mt-3 flex flex-wrap items-center gap-4 rounded-lg bg-surface-secondary/50 px-3 py-2">
      <span className="text-sm font-medium text-content-primary">
        {t('settings.theme_schedule_dark', { defaultValue: 'Dark' })}
      </span>
      {select('darkFrom', t('settings.theme_schedule_from', { defaultValue: 'from' }))}
      {select('darkTo', t('settings.theme_schedule_to', { defaultValue: 'until' }))}
    </div>
  );
}

function InterfaceModeCard() {
  const { t } = useTranslation();
  const mode = useViewModeStore((s) => s.mode);
  const setMode = useViewModeStore((s) => s.setMode);
  const isAdvanced = mode === 'advanced';

  return (
    <Card>
      <CardHeader
        title={t('settings.interface_mode_title', { defaultValue: 'Interface Mode' })}
        subtitle={t('settings.interface_mode_subtitle', { defaultValue: 'Control which features are visible in the navigation' })}
      />
      <CardContent>
        <div className="flex gap-3">
          <button
            onClick={() => setMode('simple')}
            aria-pressed={!isAdvanced}
            aria-label={t('nav.mode_simple', { defaultValue: 'Simple' })}
            className={`flex-1 flex flex-col items-center gap-2 rounded-xl px-4 py-4 border-2 transition-all ${
              !isAdvanced
                ? 'border-oe-blue bg-oe-blue-subtle text-oe-blue-text'
                : 'border-transparent hover:bg-surface-secondary text-content-secondary hover:text-content-primary'
            }`}
          >
            <span className="text-sm font-semibold">{t('nav.mode_simple', { defaultValue: 'Simple' })}</span>
            <span className="text-xs text-center leading-snug">{t('settings.mode_simple_detail', { defaultValue: 'Essential estimation tools. Clean interface for focused work.' })}</span>
            <span className={`mt-1 inline-flex h-5 items-center rounded-full px-2 text-2xs font-semibold tracking-wide ${
              !isAdvanced ? 'bg-oe-blue/15 text-oe-blue' : 'bg-surface-tertiary text-content-tertiary'
            }`}>STD</span>
          </button>
          <button
            onClick={() => setMode('advanced')}
            aria-pressed={isAdvanced}
            aria-label={t('nav.mode_advanced', { defaultValue: 'Advanced' })}
            className={`flex-1 flex flex-col items-center gap-2 rounded-xl px-4 py-4 border-2 transition-all ${
              isAdvanced
                ? 'border-oe-blue bg-oe-blue-subtle text-oe-blue-text'
                : 'border-transparent hover:bg-surface-secondary text-content-secondary hover:text-content-primary'
            }`}
          >
            <span className="text-sm font-semibold">{t('nav.mode_advanced', { defaultValue: 'Advanced' })}</span>
            <span className="text-xs text-center leading-snug">{t('settings.mode_advanced_detail', { defaultValue: 'Full professional toolset with all modules and features visible.' })}</span>
            <span className={`mt-1 inline-flex h-5 items-center rounded-full px-2 text-2xs font-semibold tracking-wide ${
              isAdvanced ? 'bg-oe-blue/15 text-oe-blue' : 'bg-surface-tertiary text-content-tertiary'
            }`}>PRO</span>
          </button>
        </div>
        <Link
          to="/modules"
          className="mt-4 flex items-center gap-2 rounded-lg border border-border-light bg-surface-secondary/40 px-4 py-3 text-left transition-all hover:bg-surface-secondary hover:border-border"
        >
          <Package size={16} className="shrink-0 text-oe-blue" />
          <div className="min-w-0">
            <span className="text-sm font-medium text-content-primary">
              {t('settings.modules_link_title', { defaultValue: 'Modules' })}
            </span>
            <p className="text-xs text-content-tertiary mt-0.5">
              {t('settings.modules_link_desc', { defaultValue: 'Enable, disable, and configure individual modules in the Modules section.' })}
            </p>
          </div>
          <ChevronRight size={16} className="ml-auto shrink-0 text-content-quaternary" />
        </Link>
        <Link
          to="/governance"
          className="mt-2 flex items-center gap-2 rounded-lg border border-border-light bg-surface-secondary/40 px-4 py-3 text-left transition-all hover:bg-surface-secondary hover:border-border"
        >
          <Scale size={16} className="shrink-0 text-oe-blue" />
          <div className="min-w-0">
            <span className="text-sm font-medium text-content-primary">
              {t('settings.governance_link_title', { defaultValue: 'Governance' })}
            </span>
            <p className="text-xs text-content-tertiary mt-0.5">
              {t('settings.governance_link_desc', { defaultValue: 'Permissions, approval routes and validation rules in the Governance section.' })}
            </p>
          </div>
          <ChevronRight size={16} className="ml-auto shrink-0 text-content-quaternary" />
        </Link>
      </CardContent>
    </Card>
  );
}

function AppearanceCard() {
  const { t } = useTranslation();
  const theme = useThemeStore((s) => s.theme);
  const setTheme = useThemeStore((s) => s.setTheme);

  return (
    <Card>
      <CardHeader
        title={t('settings.appearance_title', { defaultValue: 'Appearance' })}
        subtitle={t('settings.appearance_subtitle', {
          defaultValue: 'Choose your preferred color scheme',
        })}
      />
      <CardContent>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {THEME_OPTIONS.map((option) => {
            const isActive = theme === option.value;
            const Icon = option.icon;
            return (
              <button
                key={option.value}
                onClick={() => setTheme(option.value)}
                aria-pressed={isActive}
                aria-label={t(option.labelKey, { defaultValue: option.defaultLabel })}
                className={`flex min-w-0 items-center justify-center gap-2 rounded-lg px-2 py-2.5 text-center transition-all duration-normal ease-oe ${
                  isActive
                    ? 'bg-oe-blue-subtle border-2 border-oe-blue text-oe-blue-text'
                    : 'border-2 border-transparent hover:bg-surface-secondary text-content-secondary hover:text-content-primary'
                }`}
              >
                <Icon size={20} strokeWidth={1.75} className="shrink-0" />
                <span className="truncate text-sm font-medium">
                  {t(option.labelKey, { defaultValue: option.defaultLabel })}
                </span>
              </button>
            );
          })}
        </div>
        {theme === 'schedule' && <ThemeScheduleSetting />}
        <TextSizeSetting />
      </CardContent>
    </Card>
  );
}

// ── Profile Card ─────────────────────────────────────────────────────────────

interface ProfileCardProps {
  profile: UserProfile | undefined;
  loading: boolean;
  editing: boolean;
  setEditing: (v: boolean) => void;
  formName: string;
  setFormName: (v: string) => void;
  onSave: () => void;
  saving: boolean;
  onRetry: () => void;
}

function ProfileCard({ profile, loading, editing, setEditing, formName, setFormName, onSave, saving, onRetry }: ProfileCardProps) {
  const { t } = useTranslation();

  return (
    <Card className="lg:col-span-2">
      <CardHeader
        title={t('settings.profile_title', { defaultValue: 'Profile' })}
        subtitle={t('settings.profile_subtitle', { defaultValue: 'Your personal information and account status' })}
      />
      <CardContent>
        {profile ? (
          <div className="flex flex-col sm:flex-row sm:items-start gap-5">
            <AvatarEditor name={profile.full_name} avatarUrl={profile.avatar_url} />

            {/* Info */}
            <div className="flex-1 min-w-0 space-y-3">
              {/* Name + edit */}
              <div>
                <label className="text-2xs uppercase tracking-wider text-content-tertiary font-semibold">
                  {t('settings.full_name', { defaultValue: 'Full name' })}
                </label>
                {editing ? (
                  <div className="mt-1 flex items-center gap-2">
                    <input
                      value={formName}
                      onChange={(e) => setFormName(e.target.value)}
                      className="oe-input max-w-xs"
                      placeholder={t('settings.full_name', { defaultValue: 'Full name' })}
                      autoFocus
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') onSave();
                        if (e.key === 'Escape') setEditing(false);
                      }}
                    />
                    <Button
                      onClick={onSave}
                      disabled={!formName.trim() || saving}
                      loading={saving}
                      size="sm"
                      icon={!saving ? <Save size={14} /> : undefined}
                    >
                      {t('common.save', { defaultValue: 'Save' })}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => setEditing(false)}
                    >
                      {t('common.cancel', { defaultValue: 'Cancel' })}
                    </Button>
                  </div>
                ) : (
                  <div className="mt-0.5 flex items-center gap-2">
                    <div className="text-lg font-semibold text-content-primary truncate">{profile.full_name}</div>
                    <button
                      onClick={() => {
                        setFormName(profile.full_name || '');
                        setEditing(true);
                      }}
                      className="flex h-7 w-7 items-center justify-center rounded-md text-content-tertiary hover:bg-surface-secondary hover:text-content-secondary transition-colors"
                      aria-label={t('settings.edit_profile', { defaultValue: 'Edit profile name' })}
                      title={t('common.edit', { defaultValue: 'Edit' })}
                    >
                      <Pencil size={14} />
                    </button>
                  </div>
                )}
              </div>

              {/* Meta grid */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-3 border-t border-border-light">
                <div>
                  <span className="text-2xs uppercase tracking-wider text-content-tertiary font-semibold block">
                    {t('settings.email_label', { defaultValue: 'Email' })}
                  </span>
                  <div className="mt-0.5 text-sm text-content-primary truncate">{profile.email}</div>
                </div>
                <div>
                  <span className="text-2xs uppercase tracking-wider text-content-tertiary font-semibold block">
                    {t('settings.role_label', { defaultValue: 'Role' })}
                  </span>
                  <div className="mt-0.5">
                    <Badge variant="blue" size="sm">{profile.role}</Badge>
                  </div>
                </div>
                <div>
                  <span className="text-2xs uppercase tracking-wider text-content-tertiary font-semibold block">
                    {t('settings.status', { defaultValue: 'Status' })}
                  </span>
                  <div className="mt-0.5">
                    <Badge variant={profile.is_active ? 'success' : 'error'} size="sm" dot>
                      {profile.is_active
                        ? t('settings.active', { defaultValue: 'Active' })
                        : t('settings.inactive', { defaultValue: 'Inactive' })}
                    </Badge>
                  </div>
                </div>
              </div>

              {/* Member since */}
              <div className="text-xs text-content-tertiary">
                {t('settings.member_since', { defaultValue: 'Member since' })}{' '}
                <span className="text-content-secondary font-medium">
                  {new Date(profile.created_at).toLocaleDateString(getIntlLocale())}
                </span>
              </div>
            </div>
          </div>
        ) : loading ? (
          <div className="flex items-center gap-5">
            <Skeleton className="h-20 w-20 rounded-2xl" />
            <div className="space-y-2 flex-1">
              <Skeleton className="h-4 w-32" />
              <Skeleton className="h-3 w-48" />
              <Skeleton className="h-5 w-16 rounded-full" />
            </div>
          </div>
        ) : (
          <div className="flex flex-col items-start gap-3">
            <p className="text-sm text-content-secondary">
              {t('settings.profile_error', { defaultValue: 'Could not load profile' })}
            </p>
            <Button variant="secondary" size="sm" onClick={onRetry}>
              {t('common.retry', { defaultValue: 'Retry' })}
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

// ── Demo account login (admin) ────────────────────────────────────────────────

interface DemoLoginSetting {
  /** The admin's explicit on/off choice (persisted server-side). */
  enabled: boolean;
  /** Whether any demo account is installed on this server at all. */
  seeded: boolean;
  /** What the sign-in screen honours: enabled AND seeded. */
  effective: boolean;
}

/**
 * Admin-only row that turns the password-free "Try demo" sign-in on or off.
 *
 * Rendered only for admins (the parent gates on role), so its query runs only
 * for a caller allowed to read the setting. The switch flips optimistically and
 * rolls back if the server rejects the change.
 */
function DemoLoginAdminRow() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  const { data, isPending, isError } = useQuery({
    queryKey: ['demo-login-setting'],
    queryFn: () => apiGet<DemoLoginSetting>('/v1/users/auth/demo-login/settings/'),
    retry: false,
    staleTime: 30_000,
  });

  const mutation = useMutation({
    mutationFn: (enabled: boolean) =>
      apiPut<DemoLoginSetting, { enabled: boolean }>(
        '/v1/users/auth/demo-login/settings/',
        { enabled },
      ),
    // Optimistic flip so the switch responds instantly; roll back on error.
    onMutate: async (enabled) => {
      await queryClient.cancelQueries({ queryKey: ['demo-login-setting'] });
      const prev = queryClient.getQueryData<DemoLoginSetting>(['demo-login-setting']);
      if (prev) {
        queryClient.setQueryData<DemoLoginSetting>(['demo-login-setting'], {
          ...prev,
          enabled,
          effective: enabled && prev.seeded,
        });
      }
      return { prev };
    },
    onError: (err: Error, _enabled, ctx) => {
      if (ctx?.prev) queryClient.setQueryData(['demo-login-setting'], ctx.prev);
      addToast({
        type: 'error',
        title: t('settings.demo_login_save_failed', { defaultValue: 'Could not update demo login' }),
        message: err.message,
      });
    },
    onSuccess: (result) => {
      queryClient.setQueryData(['demo-login-setting'], result);
      addToast({
        type: 'success',
        title: result.enabled
          ? t('settings.demo_login_on_toast', { defaultValue: 'Demo login turned on' })
          : t('settings.demo_login_off_toast', { defaultValue: 'Demo login turned off' }),
      });
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ['demo-login-setting'] });
    },
  });

  // Hide the row entirely if the setting could not be read (e.g. an older
  // backend without the endpoint) so a non-admin-relevant error never shows.
  if (isError) return null;

  const enabled = data?.enabled ?? false;
  const busy = isPending || mutation.isPending;

  return (
    <div className="mt-3 flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3 rounded-lg border border-border-light bg-surface-elevated px-4 py-3">
      <div className="min-w-0">
        <p className="text-sm font-medium text-content-primary">
          {t('settings.demo_login_title', { defaultValue: 'Public demo account login' })}
        </p>
        <p className="text-xs text-content-secondary mt-0.5">
          {t('settings.demo_login_desc', {
            defaultValue:
              'Controls the one-tap "Try demo" button on the sign-in screen, which lets anyone in with the shared demo account and no password. Turn it off to require real credentials. Your own accounts are not affected.',
          })}
        </p>
        {data && !data.seeded && (
          <p className="text-xs text-content-tertiary mt-1">
            {t('settings.demo_login_not_seeded', {
              defaultValue:
                'No demo account is installed on this server, so the demo button stays hidden whatever this is set to.',
            })}
          </p>
        )}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={enabled}
        aria-label={t('settings.demo_login_title', { defaultValue: 'Public demo account login' })}
        disabled={busy}
        onClick={() => mutation.mutate(!enabled)}
        className={`relative mt-0.5 inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors duration-normal ease-oe focus:outline-none focus:ring-2 focus:ring-oe-blue/40 disabled:opacity-50 disabled:cursor-not-allowed ${
          enabled ? 'bg-oe-blue' : 'bg-surface-tertiary'
        }`}
      >
        <span
          className={`inline-block h-5 w-5 transform rounded-full bg-white shadow transition-transform duration-normal ease-oe ${
            enabled ? 'translate-x-5' : 'translate-x-0.5'
          }`}
        />
      </button>
    </div>
  );
}

// ── Tab definitions ──────────────────────────────────────────────────────────

type SettingsTab = 'general' | 'dashboard' | 'team' | 'company' | 'account' | 'market' | 'einvoice' | 'converters' | 'ai' | 'security' | 'integrations' | 'datafeeds' | 'developer' | 'packages' | 'modules' | 'governance' | 'identity' | 'audit' | 'advanced';

interface TabDef {
  id: SettingsTab;
  labelKey: string;
  defaultLabel: string;
  icon: typeof User;
  descKey: string;
  descDefault: string;
}

const DEFAULT_TAB: TabDef = {
  id: 'general',
  labelKey: 'settings.tab_general',
  defaultLabel: 'General',
  icon: SlidersHorizontal,
  descKey: 'settings.tab_general_desc',
  descDefault: 'Profile, theme, and interface mode',
};

const TABS: readonly TabDef[] = [
  DEFAULT_TAB,
  { id: 'dashboard',    labelKey: 'settings.tab_dashboard',    defaultLabel: 'Dashboard',    icon: LayoutGrid, descKey: 'settings.tab_dashboard_desc',  descDefault: 'Reorder, show or hide dashboard sections' },
  { id: 'account',      labelKey: 'settings.tab_account',      defaultLabel: 'Account',      icon: User,     descKey: 'settings.tab_account_desc',      descDefault: 'Password and sign out' },
  { id: 'team',         labelKey: 'settings.tab_team',         defaultLabel: 'Team & Plan',  icon: Users,    descKey: 'settings.tab_team_desc',         descDefault: 'Members, roles, and license' },
  // Company & documents - logos and the letterhead printed on exported
  // documents. Visible to everyone; the panel is read-only below admin.
  { id: 'company',      labelKey: 'settings.tab_company',      defaultLabel: 'Documents & templates', icon: Building2, descKey: 'settings.tab_company_desc', descDefault: 'Logos, letterhead, and how printed documents look' },
  // Market & standards: country, packs, standards and units; language and formats sit below as display formats.
  { id: 'market',       labelKey: 'settings.tab_market',       defaultLabel: 'Market & standards', icon: Globe, descKey: 'settings.tab_market_desc', descDefault: 'Country, packs, standards and units' },
  { id: 'einvoice',     labelKey: 'settings.tab_einvoice',     defaultLabel: 'E-invoice',    icon: ReceiptText, descKey: 'settings.tab_einvoice_desc',  descDefault: 'Seller identity and bank account for electronic invoices' },
  { id: 'converters',   labelKey: 'settings.tab_converters',   defaultLabel: 'Converters',  icon: Layers,   descKey: 'settings.tab_converters_desc',   descDefault: 'DDC converters - installed versions and GitHub sources' },
  { id: 'ai',           labelKey: 'settings.tab_ai',           defaultLabel: 'AI',           icon: Sparkles, descKey: 'settings.tab_ai_desc',           descDefault: 'AI provider and semantic search' },
  { id: 'security',     labelKey: 'settings.tab_security',     defaultLabel: 'Data & Security', icon: ShieldCheck, descKey: 'settings.tab_security_desc', descDefault: 'Where your data lives and what leaves this instance' },
  { id: 'integrations', labelKey: 'settings.tab_integrations', defaultLabel: 'Integrations', icon: Plug,     descKey: 'settings.tab_integrations_desc', descDefault: 'Slack, Teams, Telegram, webhooks' },
  { id: 'datafeeds',    labelKey: 'settings.tab_datafeeds',    defaultLabel: 'Data feeds',   icon: Database, descKey: 'settings.tab_datafeeds_desc',    descDefault: 'Tables for Excel, Power Query and BI tools' },
  { id: 'developer',    labelKey: 'settings.tab_developer',    defaultLabel: 'Developer',    icon: KeyRound, descKey: 'settings.tab_developer_desc',    descDefault: 'API keys and signed webhooks for your own systems' },
  // Modules — installing and removing backend modules. Visible to everyone
  // (seeing what this instance runs is not privileged), but the toggles are
  // admin-only inside the panel because `system.modules.enable/disable` is.
  { id: 'packages',     labelKey: 'settings.tab_packages',     defaultLabel: 'Packages & modules', icon: Boxes, descKey: 'settings.tab_packages_desc', descDefault: 'Installed solution packages, add a package, switch single modules' },
  { id: 'modules',      labelKey: 'settings.tab_modules',      defaultLabel: 'Modules',      icon: Package,  descKey: 'settings.tab_modules_desc',      descDefault: 'Install or remove modules and see what depends on what' },
  // Audit log — moved here from the sidebar admin grid. Manager+ only; the
  // page component enforces `audit.view` on the backend, and we role-gate the
  // tab itself in the component so it never shows for viewers/editors.
  { id: 'governance',   labelKey: 'settings.tab_governance',   defaultLabel: 'Governance',   icon: Scale,    descKey: 'settings.tab_governance_desc',   descDefault: 'Permissions, approval routes, and validation rules' },
  // Single sign-on provisioning (SCIM). Admin only: it hands out a token that creates accounts.
  { id: 'identity',     labelKey: 'settings.tab_identity',     defaultLabel: 'Identity',     icon: KeyRound, descKey: 'settings.tab_identity_desc',     descDefault: 'Connect your identity provider: SCIM provisioning and group roles' },
  { id: 'audit',        labelKey: 'settings.tab_audit',        defaultLabel: 'Audit log',    icon: ScrollText, descKey: 'settings.tab_audit_desc',      descDefault: 'Read-only timeline of every recorded change' },
  { id: 'advanced',     labelKey: 'settings.tab_advanced',     defaultLabel: 'Advanced',     icon: Wrench,   descKey: 'settings.tab_advanced_desc',     descDefault: 'Backup, databases, setup wizard' },
];

// ── Main Settings Page ───────────────────────────────────────────────────────

export function SettingsPage() {
  // Remounts the cards a work mode changes, so they show its values.
  const [modeKey, setModeKey] = useState(0);
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const logout = useAuthStore((s) => s.logout);
  const setTokens = useAuthStore((s) => s.setTokens);
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  const [editingProfile, setEditingProfile] = useState(false);
  const [profileForm, setProfileForm] = useState({ full_name: '' });
  const [showDeleteAccount, setShowDeleteAccount] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const deleteAccountMutation = useMutation({
    mutationFn: (secret: string) =>
      apiDelete('/v1/users/me/', { current_password: secret, confirm: secret }),
    onSuccess: () => {
      logout();
      window.location.href = '/login';
    },
    onError: (err: unknown) => {
      const msg = err instanceof Error ? err.message : '';
      setDeleteError(
        msg ||
          t('settings.delete_account_error', {
            defaultValue: 'Could not erase the account. Check the value you entered and try again.',
          }),
      );
    },
  });

  // ── Remove demo data (admin only) ────────────────────────────────────
  const [showPurgeDemo, setShowPurgeDemo] = useState(false);

  const purgeDemoMutation = useMutation({
    mutationFn: () => apiPost<{ deleted: number }>('/v1/projects/demo-data/purge/', {}),
    onSuccess: (data) => {
      setShowPurgeDemo(false);
      invalidateProjectLists(queryClient);
      queryClient.invalidateQueries({ queryKey: ['project'] });
      addToast({
        type: 'success',
        title: t('settings.demo_data_removed_title', { defaultValue: 'Sample data removed' }),
        message: t('settings.demo_data_removed_message', {
          defaultValue: '{{count}} sample projects were deleted. They will not be recreated on restart.',
          count: data.deleted,
        }),
      });
    },
    onError: (error: Error) => {
      setShowPurgeDemo(false);
      addToast({
        type: 'error',
        title: t('settings.demo_data_remove_failed', { defaultValue: 'Could not remove sample data' }),
        message: error.message,
      });
    },
  });

  const { data: profile, isPending: profileLoading } = useQuery({
    queryKey: ['me'],
    queryFn: () => apiGet<UserProfile>('/v1/users/me/'),
    retry: false,
  });

  const profileMutation = useMutation({
    mutationFn: (data: { full_name: string }) =>
      apiPatch<UserProfile>('/v1/users/me/', data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['me'] });
      // The dashboard greeting and other shell surfaces read the name from the
      // auth store, not from ['me']; refresh it so a rename shows at once.
      void useAuthStore.getState().syncRoleFromServer();
      setEditingProfile(false);
      addToast({ type: 'success', title: t('toasts.profile_updated', { defaultValue: 'Profile updated' }) });
    },
    onError: (error: Error) => {
      addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: error.message });
    },
  });

  // ── Change password ──────────────────────────────────────────────────
  const [pwForm, setPwForm] = useState({ current: '', new_: '', confirm: '' });
  const [showPwFields, setShowPwFields] = useState(false);

  const pwMutation = useMutation({
    mutationFn: (body: { current_password: string; new_password: string }) =>
      apiPost<{ access_token: string; refresh_token: string }>('/v1/users/me/change-password/', body),
    onSuccess: (data) => {
      const remember = localStorage.getItem('oe_remember') === '1';
      const email = useAuthStore.getState().userEmail ?? undefined;
      setTokens(data.access_token, data.refresh_token, remember, email);
      setPwForm({ current: '', new_: '', confirm: '' });
      setShowPwFields(false);
      addToast({ type: 'success', title: t('settings.password_changed', { defaultValue: 'Password changed successfully' }) });
    },
    onError: (error: Error) => {
      addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: error.message });
    },
  });

  const pwValid = pwForm.current.length >= 8 && pwForm.new_.length >= 8 && pwForm.new_ === pwForm.confirm;

  // ── Tab state with URL sync ──────────────────────────────────────────
  const [searchParams, setSearchParams] = useSearchParams();
  // Resolve legacy/renamed tab ids so old bookmarks keep working.
  // ``?tab=bimcad`` was the pre-v4.6 id for the CAD/BIM panel which was
  // renamed to ``converters`` in #76 — landing on the stale URL used to
  // silently fall back to General, making it look like the redesign had
  // been reverted.
  const TAB_ALIASES: Record<string, SettingsTab> = {
    bimcad: 'converters',
    'bim-cad': 'converters',
    'bim_cad': 'converters',
    cad: 'converters',
    mcp: 'integrations',
    regional: 'market',
    // The Letters tab was folded into Documents & templates; its saved wording opens there.
    letters: 'company',
  };
  // Audit log is Manager+ only. Hide the tab for everyone else so a viewer
  // never lands on a section that 403s on load. The backend `audit.view`
  // permission stays authoritative; this just keeps the strip tidy.
  const userRole = useAuthStore((s) => s.userRole);
  const canViewAudit = userRole === 'admin' || userRole === 'manager';
  // Seller identity and the bank account are Manager+ for the same reason:
  // saving them is `finance.einvoice_settings`, so the only action this panel
  // offers would 403 for anyone else, and a form that cannot be submitted is
  // the dead end this screen was built to remove.
  const canEditEInvoice = userRole === 'admin' || userRole === 'manager';
  const visibleTabs = useMemo(
    () =>
      TABS.filter(
        (tab) =>
          (tab.id !== 'audit' || canViewAudit) &&
          (tab.id !== 'einvoice' || canEditEInvoice) &&
          (tab.id !== 'identity' || userRole === 'admin'),
      ),
    [canViewAudit, canEditEInvoice, userRole],
  );

  const rawTab = searchParams.get('tab') ?? '';
  const initialTab = (TAB_ALIASES[rawTab] ?? (rawTab as SettingsTab)) || 'general';
  const validTabIds = useMemo(() => visibleTabs.map((t) => t.id), [visibleTabs]);
  const [activeTab, setActiveTab] = useState<SettingsTab>(
    validTabIds.includes(initialTab) ? initialTab : 'general',
  );

  // A link that only changes the query string (the branding editor's "logo and
  // company details for documents") leaves this page mounted, so the tab has to
  // follow the URL rather than read it once on mount. The functional update
  // keeps the active tab out of the dependencies, so a click, which sets both
  // at once, cannot bounce between the old and the new value.
  useEffect(() => {
    if (validTabIds.includes(initialTab)) {
      setActiveTab((current) => (current === initialTab ? current : initialTab));
    }
  }, [initialTab, validTabIds]);

  const handleTabChange = useCallback((id: SettingsTab) => {
    setActiveTab(id);
    const params = new URLSearchParams(searchParams);
    params.set('tab', id);
    setSearchParams(params, { replace: true });
    // Scroll panel back to top so new tab content starts at the visual anchor
    if (typeof window !== 'undefined') {
      const panel = document.getElementById('settings-content');
      if (panel) panel.scrollTo?.({ top: 0, behavior: 'smooth' });
    }
  }, [searchParams, setSearchParams]);

  // Arrow-key keyboard nav for the settings tab strip. Mobile is a
  // horizontal scroll, desktop is a vertical sidebar — accept both
  // orientations so the same handler serves both. (WCAG 2.1.1)
  const onTabKeyDown = useTabKeyboardNav<SettingsTab>({
    ids: validTabIds,
    activeId: activeTab,
    onChange: handleTabChange,
    orientation: 'both',
  });

  const activeTabDef: TabDef = visibleTabs.find((tab) => tab.id === activeTab) ?? DEFAULT_TAB;
  const ActiveIcon = activeTabDef.icon;

  return (
    <div className="space-y-5 animate-fade-in">
      {/* Update notification, one line. The sidebar carries the full card;
          both follow the same per-version dismissal. */}
      <UpdateInlineNotice className="mb-4" />

      <Breadcrumb items={[{ label: t('nav.settings', 'Settings') }]} />

      {/* Page header */}
      <PageHeader
        className="animate-card-in"
        srTitle={t('nav.settings', 'Settings')}
        subtitle={t('settings.subtitle', { defaultValue: 'Manage your account and preferences' })}
        actions={<ModuleGuideButton content={settingsGuide} />}
      />

      {/* Canonical module intro — pain-named, copy from MODULE_INTRO_COPY. */}
      <DismissibleInfo
        storageKey="settings"
        title={t('settings.intro_title', {
          defaultValue: 'Set the platform up once for your team',
        })}
        more={
          t('settings.intro_more', { defaultValue: '' })
            ? <IntroRichText text={t('settings.intro_more')} />
            : undefined
        }
        links={[
          {
            label: t('nav.setup_databases', { defaultValue: 'Databases & Resources' }),
            onClick: () => navigate('/setup/databases'),
          },
          {
            label: t('nav.integrations', { defaultValue: 'Integrations' }),
            onClick: () => navigate('/integrations'),
          },
          { label: t('nav.modules', { defaultValue: 'Modules' }), onClick: () => navigate('/modules') },
        ]}
      >
        {t('settings.intro_body', {
          defaultValue:
            'Connect an AI provider key, choose language, timezone and number formats, manage DDC converter versions, and wire integrations like Slack, Teams, Telegram and webhooks from one place. The Advanced tab holds backup, restore and the database setup wizard, so the choices made here flow into every module for this workspace.',
        })}
      </DismissibleInfo>

      {/* ── Two-column layout: sidebar nav + content ──────────────────── */}
      <div className="grid grid-cols-1 lg:grid-cols-[240px_minmax(0,1fr)] gap-6 lg:gap-8">
        {/* Sticky sidebar (desktop) / horizontal pills (mobile) */}
        <aside className="lg:sticky lg:top-4 lg:self-start">
          {/* Mobile: horizontal scrollable pills */}
          <div
            role="tablist"
            aria-label={t('nav.settings', 'Settings')}
            aria-orientation="horizontal"
            data-testid="settings-tabs"
            onKeyDown={onTabKeyDown}
            className="lg:hidden -mx-4 px-4 flex gap-2 overflow-x-auto pb-2 scrollbar-thin"
          >
            {visibleTabs.map((tab) => {
              const isActive = activeTab === tab.id;
              const Icon = tab.icon;
              return (
                <button
                  key={tab.id}
                  role="tab"
                  type="button"
                  aria-selected={isActive}
                  aria-controls="settings-content"
                  id={`settings-tab-${tab.id}`}
                  data-testid={`settings-tab-${tab.id}`}
                  tabIndex={isActive ? 0 : -1}
                  onClick={() => handleTabChange(tab.id)}
                  className={`shrink-0 inline-flex items-center gap-2 px-3.5 py-2 rounded-full text-sm font-medium transition-all ${
                    isActive
                      ? 'bg-oe-blue text-content-inverse shadow-xs'
                      : 'bg-surface-secondary text-content-secondary hover:bg-surface-tertiary hover:text-content-primary'
                  }`}
                >
                  <Icon size={14} strokeWidth={2} />
                  {t(tab.labelKey, { defaultValue: tab.defaultLabel })}
                </button>
              );
            })}
          </div>

          {/* Desktop: vertical sidebar nav */}
          <nav
            role="tablist"
            aria-label={t('nav.settings', 'Settings')}
            aria-orientation="vertical"
            onKeyDown={onTabKeyDown}
            className="hidden lg:flex flex-col gap-1 rounded-xl border border-border-light bg-surface-elevated p-2 shadow-xs"
          >
            {visibleTabs.map((tab) => {
              const isActive = activeTab === tab.id;
              const Icon = tab.icon;
              return (
                <button
                  key={tab.id}
                  role="tab"
                  type="button"
                  aria-selected={isActive}
                  aria-controls="settings-content"
                  id={`settings-tab-${tab.id}-desktop`}
                  data-testid={`settings-tab-${tab.id}-desktop`}
                  tabIndex={isActive ? 0 : -1}
                  onClick={() => handleTabChange(tab.id)}
                  className={`group flex items-center gap-3 rounded-lg px-3 py-2.5 text-left transition-all duration-fast ${
                    isActive
                      ? 'bg-oe-blue-subtle text-oe-blue-text'
                      : 'text-content-secondary hover:bg-surface-secondary hover:text-content-primary'
                  }`}
                >
                  <Icon size={16} strokeWidth={2} className="shrink-0" />
                  <span className="text-sm font-medium flex-1 truncate">
                    {t(tab.labelKey, { defaultValue: tab.defaultLabel })}
                  </span>
                  {isActive && (
                    <ChevronRight size={14} className="shrink-0 opacity-70" />
                  )}
                </button>
              );
            })}
          </nav>

          {/* About link */}
          <div className="hidden lg:block mt-4 px-3 text-center">
            <Link
              to="/about"
              className="inline-flex items-center gap-1 text-xs text-content-tertiary hover:text-oe-blue transition-colors"
            >
              {t('settings.about_link', { defaultValue: 'About OpenConstructionERP' })}
              <ChevronRight size={12} />
            </Link>
          </div>
        </aside>

        {/* ── Tab content ──────────────────────────────────────────── */}
        <div
          id="settings-content"
          role="tabpanel"
          aria-labelledby={`settings-tab-${activeTab}-desktop`}
          className="min-w-0"
        >
          {/* Active section header */}
          <div className="mb-5 flex items-start gap-3 animate-card-in">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-oe-blue/10 text-oe-blue">
              <ActiveIcon size={20} strokeWidth={2} />
            </div>
            <div className="min-w-0">
              <h2 className="oe-section-title">
                {t(activeTabDef.labelKey, { defaultValue: activeTabDef.defaultLabel })}
              </h2>
              <p className="text-sm text-content-secondary mt-0.5">
                {t(activeTabDef.descKey, { defaultValue: activeTabDef.descDefault })}
              </p>
            </div>
          </div>

          {/* Cards grid: 2 cols desktop, 1 col mobile, top-aligned so a short card
              never stretches to its tall neighbour. Full width via `lg:col-span-2`. */}
          <div className="grid grid-cols-1 lg:grid-cols-2 items-start gap-5 [&>*]:animate-card-in">

          {/* ── GENERAL ──────────────────────────────────────────── */}
          {activeTab === 'general' && (
            <>
              <ProfileCard
                profile={profile}
                loading={profileLoading}
                editing={editingProfile}
                setEditing={setEditingProfile}
                formName={profileForm.full_name}
                setFormName={(v) => setProfileForm({ full_name: v })}
                onSave={() => profileMutation.mutate({ full_name: profileForm.full_name })}
                saving={profileMutation.isPending}
                onRetry={() => queryClient.invalidateQueries({ queryKey: ['me'] })}
              />
              {/* Short cards stack on the left so the tall Style card has a partner column. */}
              <div className="flex min-w-0 flex-col gap-5">
                <AppearanceCard />
                <InterfaceModeCard />
              </div>
              <WorkModesCard onApplied={() => setModeKey((k) => k + 1)} />
              <AppearanceStyleCard key={`style-${modeKey}`} />
              <MenuAppearanceCard />
              <MenuSizeCard />
              <WorkspaceBrandCard />
              <WorkPrefsCard />
              <TableOptionsCard key={`tables-${modeKey}`} />
              <TopBarCard />
              <SidebarFooterCard />
              <FloatingButtonsCard />
              <LearningTipsCard />
              <NotificationChannelsCard />
              <ChordShortcutsCard />
            </>
          )}

          {/* ── DASHBOARD LAYOUT ─────────────────────────────────── */}
          {activeTab === 'dashboard' && (
            <Card className="lg:col-span-2">
              <CardHeader
                title={t('dashboard.layout.title', { defaultValue: 'Customize dashboard' })}
                subtitle={t('settings.dashboard_layout_subtitle', {
                  defaultValue:
                    'Choose which sections appear on your dashboard and in what order. This is personal to you and saved to this browser.',
                })}
              />
              <CardContent>
                <DashboardLayoutManager />
              </CardContent>
            </Card>
          )}

          {/* ── ACCOUNT ──────────────────────────────────────────── */}
          {activeTab === 'account' && (
            <>
              {/* Change password */}
              <Card className="lg:col-span-2">
                <CardHeader
                  title={t('settings.change_password_title', { defaultValue: 'Change Password' })}
                  subtitle={t('settings.change_password_subtitle', { defaultValue: 'Update your account password. Minimum 8 characters.' })}
                />
                <CardContent>
                  {showPwFields ? (
                    <form
                      className="space-y-4 max-w-md"
                      onSubmit={(e) => {
                        e.preventDefault();
                        if (pwValid && !pwMutation.isPending) {
                          pwMutation.mutate({ current_password: pwForm.current, new_password: pwForm.new_ });
                        }
                      }}
                    >
                      <div>
                        <label htmlFor="pw-current" className="oe-label">
                          {t('settings.current_password', { defaultValue: 'Current password' })}
                        </label>
                        <input
                          id="pw-current"
                          type="password"
                          autoComplete="current-password"
                          className="oe-input"
                          value={pwForm.current}
                          onChange={(e) => setPwForm((f) => ({ ...f, current: e.target.value }))}
                        />
                      </div>
                      <div>
                        <label htmlFor="pw-new" className="oe-label">
                          {t('settings.new_password', { defaultValue: 'New password' })}
                        </label>
                        <input
                          id="pw-new"
                          type="password"
                          autoComplete="new-password"
                          className="oe-input"
                          placeholder={t('settings.password_min_hint', { defaultValue: 'Minimum 8 characters' })}
                          value={pwForm.new_}
                          onChange={(e) => setPwForm((f) => ({ ...f, new_: e.target.value }))}
                        />
                        <p className="mt-1 text-xs text-content-tertiary">
                          {t('settings.password_min_hint', { defaultValue: 'Minimum 8 characters' })}
                        </p>
                      </div>
                      <div>
                        <label htmlFor="pw-confirm" className="oe-label">
                          {t('settings.confirm_new_password', { defaultValue: 'Confirm new password' })}
                        </label>
                        <input
                          id="pw-confirm"
                          type="password"
                          autoComplete="new-password"
                          className="oe-input"
                          value={pwForm.confirm}
                          onChange={(e) => setPwForm((f) => ({ ...f, confirm: e.target.value }))}
                        />
                        {pwForm.confirm && pwForm.new_ !== pwForm.confirm && (
                          <p className="mt-1 text-xs text-semantic-error">
                            {t('settings.passwords_mismatch', { defaultValue: 'Passwords do not match' })}
                          </p>
                        )}
                      </div>
                      <div className="flex gap-2 pt-1">
                        <Button type="submit" disabled={!pwValid || pwMutation.isPending} loading={pwMutation.isPending}>
                          {t('settings.update_password', { defaultValue: 'Update Password' })}
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          onClick={() => { setPwForm({ current: '', new_: '', confirm: '' }); setShowPwFields(false); }}
                        >
                          {t('common.cancel', { defaultValue: 'Cancel' })}
                        </Button>
                      </div>
                    </form>
                  ) : (
                    <Button variant="secondary" onClick={() => setShowPwFields(true)} icon={<Lock size={14} />}>
                      {t('settings.change_password', { defaultValue: 'Change Password' })}
                    </Button>
                  )}
                </CardContent>
              </Card>

              {/* Danger zone */}
              <Card className="lg:col-span-2 border-semantic-error/30 bg-semantic-error-bg/40">
                <CardHeader
                  title={t('settings.danger_zone_title', { defaultValue: 'Danger Zone' })}
                  subtitle={t('settings.danger_zone_subtitle', { defaultValue: 'Irreversible or sensitive account actions' })}
                  action={<ShieldAlert size={20} className="text-semantic-error" aria-hidden="true" />}
                />
                <CardContent>
                  <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 rounded-lg border border-semantic-error/20 bg-surface-elevated px-4 py-3">
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-content-primary">
                        {t('settings.sign_out_title', { defaultValue: 'Sign out of all sessions' })}
                      </p>
                      <p className="text-xs text-content-secondary mt-0.5">
                        {t('settings.sign_out_desc', { defaultValue: 'You will need to enter your credentials to access OpenConstructionERP again.' })}
                      </p>
                    </div>
                    <Button
                      variant="danger"
                      icon={<LogOut size={14} />}
                      onClick={() => { logout(); window.location.href = '/login'; }}
                    >
                      {t('settings.sign_out', { defaultValue: 'Sign Out' })}
                    </Button>
                  </div>

                  {profile?.role === 'admin' && (
                    <div className="mt-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 rounded-lg border border-semantic-error/20 bg-surface-elevated px-4 py-3">
                      <div className="min-w-0">
                        <p className="text-sm font-medium text-content-primary">
                          {t('settings.remove_demo_title', { defaultValue: 'Remove sample data and start fresh' })}
                        </p>
                        <p className="text-xs text-content-secondary mt-0.5">
                          {t('settings.remove_demo_desc', {
                            defaultValue:
                              'New installs come with a few sample projects so you can explore the platform. Remove them to start with an empty workspace. This permanently deletes the sample projects and everything inside them (BOQs, documents, schedules). Your own projects and all user accounts are kept, and the sample content will not come back on restart.',
                          })}
                        </p>
                      </div>
                      <Button
                        variant="danger"
                        icon={<Trash2 size={14} />}
                        onClick={() => setShowPurgeDemo(true)}
                      >
                        {t('settings.remove_demo_action', { defaultValue: 'Remove sample data' })}
                      </Button>
                    </div>
                  )}

                  {profile?.role === 'admin' && <DemoLeftoversPanel />}

                  {profile?.role === 'admin' && <DemoLoginAdminRow />}

                  <div className="mt-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 rounded-lg border border-semantic-error/20 bg-surface-elevated px-4 py-3">
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-content-primary">
                        {t('settings.delete_account_row_title', { defaultValue: 'Delete account' })}
                      </p>
                      <p className="text-xs text-content-secondary mt-0.5">
                        {t('settings.delete_account_row_desc', { defaultValue: 'Permanently erase your personal data. Your projects and history stay in the workspace but are no longer tied to your name.' })}
                      </p>
                    </div>
                    <Button
                      variant="danger"
                      icon={<Trash2 size={14} />}
                      onClick={() => { setDeleteError(null); setShowDeleteAccount(true); }}
                    >
                      {t('settings.delete_account_confirm', { defaultValue: 'Delete account' })}
                    </Button>
                  </div>

                  <DeleteAccountDialog
                    open={showDeleteAccount}
                    loading={deleteAccountMutation.isPending}
                    error={deleteError}
                    onCancel={() => { if (!deleteAccountMutation.isPending) setShowDeleteAccount(false); }}
                    onConfirm={(value) => { setDeleteError(null); deleteAccountMutation.mutate(value); }}
                  />

                  <ConfirmDialog
                    open={showPurgeDemo}
                    loading={purgeDemoMutation.isPending}
                    title={t('settings.remove_demo_confirm_title', { defaultValue: 'Remove sample data?' })}
                    message={t('settings.remove_demo_confirm_message', {
                      defaultValue:
                        'All sample projects and their data will be permanently deleted, including archived ones. This cannot be undone.',
                    })}
                    confirmLabel={t('settings.remove_demo_action', { defaultValue: 'Remove sample data' })}
                    onCancel={() => { if (!purgeDemoMutation.isPending) setShowPurgeDemo(false); }}
                    onConfirm={() => purgeDemoMutation.mutate()}
                  />
                </CardContent>
              </Card>
            </>
          )}

          {/* ── TEAM & PLAN ──────────────────────────────────────── */}
          {/* These panels are one block each: without the span they sit in the
              left half of the two-column grid and leave the right half empty. */}
          {activeTab === 'team' && (
            <div className="lg:col-span-2 min-w-0">
              <SettingsTeamPanel />
            </div>
          )}

          {/* ── COMPANY & DOCUMENTS ──────────────────────────────── */}
          {activeTab === 'company' && (
            <div className="lg:col-span-2 min-w-0">
              <CompanyDocumentsSettings />
            </div>
          )}

          {/* ── REGIONAL ─────────────────────────────────────────── */}
          {activeTab === 'market' && (
            <>
              <MarketSettings />
              {/* Language picker */}
              <Card className="lg:col-span-2">
                <CardHeader
                  title={t('settings.language_title', { defaultValue: 'Language & Region' })}
                  subtitle={t('settings.language_subtitle', { defaultValue: 'Choose your preferred language for the interface' })}
                />
                <CardContent>
                  <div className="grid grid-cols-3 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6 gap-2">
                    {sortLanguagesByName(SUPPORTED_LANGUAGES).map((lang) => {
                      const isActive = i18n.language === lang.code;
                      return (
                        <button
                          key={lang.code}
                          onClick={() => {
                            i18n.changeLanguage(lang.code);
                            apiPatch('/v1/users/me/', { locale: lang.code }).then(() => {
                              queryClient.invalidateQueries({ queryKey: ['me'] });
                            }).catch(() => {});
                          }}
                          aria-pressed={isActive}
                          aria-label={`${lang.name} (${lang.code})`}
                          className={`flex flex-col items-center gap-1 rounded-xl px-3 py-3 text-center transition-all duration-normal ease-oe ${
                            isActive
                              ? 'bg-oe-blue-subtle border-2 border-oe-blue text-oe-blue-text'
                              : 'border-2 border-transparent hover:bg-surface-secondary text-content-secondary hover:text-content-primary'
                          }`}
                        >
                          {/* Crisp SVG flag (the emoji flags render as bare
                              letter pairs on Windows, which is why Kyrgyz and
                              others looked flagless here). */}
                          <CountryFlag code={lang.country} size={22} />
                          {/* Visually-hidden accessible name so screen readers
                              announce the language even though the flag is
                              hidden from the a11y tree. */}
                          <span className="sr-only">{lang.name}</span>
                          <span className="text-2xs font-medium truncate w-full" title={lang.name} aria-hidden="true">
                            {lang.name}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </CardContent>
              </Card>

              {/* Regional Settings (timezone, units, formats, currency) */}
              <RegionalSettings />

              {/* Shipped countries, work calendars and tax rates (admin only) */}
              {profile?.role === 'admin' && <ReferenceDataPanel />}

              {/* Translation Manager */}
              <div>
                <TranslationManager />
              </div>
            </>
          )}

          {/* ── Converters ───────────────────────────────────────── */}
          {activeTab === 'converters' && (
            <div className="lg:col-span-2">
              <ConverterStatusPanel />
            </div>
          )}

          {/* ── AI ────────────────────────────────────────────────── */}
          {activeTab === 'ai' && (
            <>
              <div className="lg:col-span-2">
                <InfoHint
                  text={t('settings.ai_guidance_provider', { defaultValue: 'AI features (estimation, takeoff analysis, semantic search) need an AI provider. Keys are stored encrypted on your server, and the text of each AI request goes to the provider you choose. Choose a local model to keep that text on your own network.' })}
                />
              </div>
              <AIConfigurationCard />
              <div className="lg:col-span-2">
                <VectorStatusCard />
              </div>
              <div className="lg:col-span-2">
                <SemanticModelSettings />
              </div>
            </>
          )}

          {/* ── DATA & SECURITY ──────────────────────────────────── */}
          {activeTab === 'security' && (
            <div className="lg:col-span-2">
              <DataSecurityPanel />
            </div>
          )}

          {/* ── E-INVOICE ────────────────────────────────────────── */}
          {activeTab === 'einvoice' && canEditEInvoice && (
            <div className="lg:col-span-2">
              <EInvoiceSettings />
            </div>
          )}

          {/* ── MODULES ──────────────────────────────────────────── */}
          {activeTab === 'packages' && (
            <div className="lg:col-span-2">
              <PackagesSettings />
            </div>
          )}
          {activeTab === 'modules' && (
            <div className="lg:col-span-2">
              <ModulesSettings />
            </div>
          )}

          {/* ── INTEGRATIONS ─────────────────────────────────────── */}
          {activeTab === 'integrations' && (
            <div className="lg:col-span-2 space-y-6">
              <Card>
                <CardHeader
                  title={t('integrations.title', { defaultValue: 'Integrations' })}
                  subtitle={t('integrations.desc', { defaultValue: 'Connect Teams, Slack, Telegram, Discord, Webhooks' })}
                />
                <CardContent>
                  <Link
                    to="/integrations"
                    className="inline-flex items-center gap-2 px-4 py-2.5 rounded-full border border-oe-blue/20 bg-oe-blue/[0.04] text-oe-blue text-sm font-medium hover:bg-oe-blue/10 transition-colors"
                  >
                    <Plug size={14} />
                    {t('integrations.configure', { defaultValue: 'Configure Integrations' })}
                  </Link>
                </CardContent>
              </Card>
              <WebhookLeads />
              <McpSettingsPanel />
            </div>
          )}

          {/* ── DATA FEEDS ───────────────────────────────────────── */}
          {activeTab === 'datafeeds' && (<div className="lg:col-span-2"><DataFeedsSettings /></div>)}
          {/* ── DEVELOPER ────────────────────────────────────────── */}
          {activeTab === 'developer' && (
            <div className="lg:col-span-2">
              <Suspense
                fallback={
                  <div className="space-y-3" aria-busy="true">
                    <Skeleton className="h-40 w-full rounded-2xl" />
                    <Skeleton className="h-40 w-full rounded-2xl" />
                  </div>
                }
              >
                <DeveloperTab />
              </Suspense>
            </div>
          )}

          {/* ── GOVERNANCE ─────────────────────────────────────── */}
          {activeTab === 'governance' && (
            <div className="lg:col-span-2">
              <Card>
                <CardHeader
                  title={t('settings.governance_title', { defaultValue: 'Governance' })}
                  subtitle={t('settings.governance_subtitle', { defaultValue: 'Manage permissions, approval workflows, and validation rules' })}
                />
                <CardContent className="space-y-3">
                  <Link
                    to="/governance?tab=permissions"
                    className="flex items-center gap-2 rounded-lg border border-border-light bg-surface-secondary/40 px-4 py-3 text-left transition-all hover:bg-surface-secondary hover:border-border"
                  >
                    <ShieldCheck size={16} className="shrink-0 text-oe-blue" />
                    <div className="min-w-0">
                      <span className="text-sm font-medium text-content-primary">
                        {t('settings.governance_permissions', { defaultValue: 'Permissions' })}
                      </span>
                      <p className="text-xs text-content-tertiary mt-0.5">
                        {t('settings.governance_permissions_desc', { defaultValue: 'Role-based access control for modules and actions' })}
                      </p>
                    </div>
                    <ChevronRight size={16} className="ml-auto shrink-0 text-content-quaternary" />
                  </Link>
                  <Link
                    to="/governance?tab=approvals"
                    className="flex items-center gap-2 rounded-lg border border-border-light bg-surface-secondary/40 px-4 py-3 text-left transition-all hover:bg-surface-secondary hover:border-border"
                  >
                    <Scale size={16} className="shrink-0 text-oe-blue" />
                    <div className="min-w-0">
                      <span className="text-sm font-medium text-content-primary">
                        {t('settings.governance_approvals', { defaultValue: 'Approval Routes' })}
                      </span>
                      <p className="text-xs text-content-tertiary mt-0.5">
                        {t('settings.governance_approvals_desc', { defaultValue: 'Multi-step approval workflows for changes and documents' })}
                      </p>
                    </div>
                    <ChevronRight size={16} className="ml-auto shrink-0 text-content-quaternary" />
                  </Link>
                  <Link
                    to="/governance?tab=validation"
                    className="flex items-center gap-2 rounded-lg border border-border-light bg-surface-secondary/40 px-4 py-3 text-left transition-all hover:bg-surface-secondary hover:border-border"
                  >
                    <ShieldAlert size={16} className="shrink-0 text-oe-blue" />
                    <div className="min-w-0">
                      <span className="text-sm font-medium text-content-primary">
                        {t('settings.governance_validation', { defaultValue: 'Validation Rules' })}
                      </span>
                      <p className="text-xs text-content-tertiary mt-0.5">
                        {t('settings.governance_validation_desc', { defaultValue: 'Configure which validation rules apply to projects and BOQs' })}
                      </p>
                    </div>
                    <ChevronRight size={16} className="ml-auto shrink-0 text-content-quaternary" />
                  </Link>
                </CardContent>
              </Card>
            </div>
          )}

          {/* ── IDENTITY (SCIM) ──────────────────────────────────── */}
          {activeTab === 'identity' && userRole === 'admin' && (
            <div className="lg:col-span-2">
              <SamlPanel />
              <div className="mt-4">
                <ScimPanel />
              </div>
            </div>
          )}

          {/* ── AUDIT LOG ────────────────────────────────────────── */}
          {activeTab === 'audit' && canViewAudit && (
            <div className="lg:col-span-2">
              <Suspense
                fallback={
                  <div className="space-y-3" aria-busy="true">
                    <Skeleton className="h-24 w-full rounded-2xl" />
                    <Skeleton className="h-64 w-full rounded-2xl" />
                  </div>
                }
              >
                <AuditLogPanel />
              </Suspense>
            </div>
          )}

          {/* ── ADVANCED ─────────────────────────────────────────── */}
          {activeTab === 'advanced' && (
            <>
              {/* Renders nothing outside the desktop build, where the question
                  of which server this window talks to does not arise. */}
              <DesktopServerCard />

              <div className="lg:col-span-2">
                <BackupRestore />
              </div>

              <Card className="lg:col-span-2">
                <CardHeader
                  title={t('settings.maintenance_title', { defaultValue: 'Maintenance & Setup' })}
                  subtitle={t('settings.maintenance_subtitle', { defaultValue: 'Cost databases, demo data, and the initial setup wizard' })}
                />
                <CardContent>
                  <ul className="divide-y divide-border-light rounded-xl border border-border-light bg-surface-secondary/30">
                    <li className="flex flex-col sm:flex-row sm:items-center gap-3 p-4">
                      <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-oe-blue/10 text-oe-blue">
                        <Package size={20} />
                      </div>
                      <div className="flex-1 min-w-0">
                        <p className="text-sm font-semibold text-content-primary">
                          {t('settings.databases_title', { defaultValue: 'Databases & Resources' })}
                        </p>
                        <p className="text-xs text-content-secondary mt-0.5 leading-relaxed">
                          {t('settings.databases_subtitle', { defaultValue: 'Load cost databases, resource catalogs, and demo projects' })}
                        </p>
                      </div>
                      <Link to="/setup/databases" className="sm:ml-auto shrink-0">
                        <Button variant="secondary" size="sm" icon={<ChevronRight size={14} />} iconPosition="right">
                          {t('common.open', { defaultValue: 'Open' })}
                        </Button>
                      </Link>
                    </li>
                    <li className="flex flex-col sm:flex-row sm:items-center gap-3 p-4">
                      <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-oe-blue/10 text-oe-blue">
                        <Wrench size={20} />
                      </div>
                      <div className="flex-1 min-w-0">
                        <p className="text-sm font-semibold text-content-primary">
                          {t('settings.setup_wizard_title', { defaultValue: 'Setup Wizard' })}
                        </p>
                        <p className="text-xs text-content-secondary mt-0.5 leading-relaxed">
                          {t('settings.setup_wizard_subtitle', { defaultValue: 'Re-run the initial setup to change language, install databases, catalogs, or demo projects' })}
                        </p>
                      </div>
                      <Button
                        variant="secondary"
                        size="sm"
                        icon={<ChevronRight size={14} />}
                        iconPosition="right"
                        className="sm:ml-auto shrink-0"
                        onClick={() => {
                          try {
                            localStorage.removeItem('oe_onboarding_completed');
                            localStorage.removeItem('oe_onboarding_completed_version');
                            localStorage.removeItem('oe_lang_explicit');
                          } catch { /* ignore storage errors */ }
                          // Clear the server flag first: it, not this browser, decides whether the wizard shows.
                          void apiDelete('/v1/users/me/onboarding/complete/').catch(() => {}).finally(() => {
                            window.location.href = '/onboarding';
                          });
                        }}
                      >
                        {t('common.open', { defaultValue: 'Open' })}
                      </Button>
                    </li>
                  </ul>
                </CardContent>
              </Card>
            </>
          )}
          </div>{/* End cards grid */}

          {/* About link — mobile only (desktop has it in sidebar) */}
          <div className="lg:hidden mt-8 text-center">
            <Link
              to="/about"
              className="inline-flex items-center gap-1 text-sm text-content-tertiary hover:text-oe-blue transition-colors"
            >
              {t('settings.about_link', { defaultValue: 'About OpenConstructionERP' })}
              <ChevronRight size={12} />
            </Link>
          </div>
        </div>
      </div>
    </div>
  );
}

// ── Converters panel ────────────────────────────────────────────────────────
// Lists every DDC CAD/BIM converter, shows installed-vs-latest version and
// a link to the corresponding source on GitHub. Backed by
// /api/system/converters/version-check (cached server-side for 6 h).

interface ConverterRow {
  id: string;
  name: string;
  exe: string;
  installed: boolean;
  installed_version: string | null;
  installed_sha: string | null;
  latest_version: string;
  latest_size: number | null;
  latest_sha: string | null;
  format_range: string;
  is_outdated: boolean;
  download_url: string | null;
  html_url: string | null;
}

interface ConverterStatusResponse {
  converters: ConverterRow[];
  // Some payload shapes (and older clients/issue #195) name the list `results`.
  // Treat it as an alias so the panel never crashes on a shape mismatch.
  results?: ConverterRow[];
  any_outdated: boolean;
  network_ok: boolean;
  checked_at: string;
  ttl_seconds: number;
}

const DDC_REPO_URL =
  'https://github.com/datadrivenconstruction/cad2data-Revit-IFC-DWG-DGN-pipeline-with-conversion-validation-qto';

function formatBytes(n: number | null): string {
  if (n === null || n === undefined) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${fmtFixed(n / 1024, 1)} KB`;
  return `${fmtFixed(n / (1024 * 1024), 1)} MB`;
}

function ConverterStatusPanel() {
  const { t } = useTranslation();
  const { data, isLoading, isError, refetch, isFetching } = useQuery<ConverterStatusResponse>({
    queryKey: ['system', 'converters', 'version-check'],
    queryFn: () => apiGet<ConverterStatusResponse>('/system/converters/version-check'),
    staleTime: 5 * 60 * 1000,
  });

  return (
    <div className="space-y-4">
      <ConverterReleaseNotice />
      {/* Live health banner — same component used on /bim. Surfaces smoke
       *  tests (verify=true), one-click install / update / re-check actions
       *  with live progress, and a top-level "{{ok}}/{{total}} working"
       *  pill. Requested for parity with the BIM section: version checks and
       *  a view of which versions the platform is actually running. */}
      <BIMConverterStatusBanner />

      <Card>
      <CardHeader
        title={t('settings.converters_title', { defaultValue: 'Release packages' })}
        subtitle={t('settings.converters_subtitle', {
          defaultValue:
            'DDC converter release: the installed package and the latest one on GitHub.',
        })}
        action={
          <button
            type="button"
            onClick={() => refetch()}
            className="inline-flex items-center gap-1.5 rounded-md border border-border-light px-2.5 py-1 text-xs font-medium text-content-secondary hover:bg-surface-secondary hover:text-content-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
            disabled={isFetching}
            aria-label={t('common.refresh', { defaultValue: 'Refresh' })}
          >
            {isFetching ? <Loader2 size={12} className="animate-spin" /> : <Package size={12} />}
            {t('common.refresh', { defaultValue: 'Refresh' })}
          </button>
        }
      />
      <CardContent>
        <div className="mb-4 flex items-center justify-between gap-3 rounded-lg border border-border-light bg-surface-secondary/40 px-3.5 py-2.5">
          <div className="min-w-0">
            <p className="text-xs font-semibold text-content-primary">
              {t('settings.converters_source_title', {
                defaultValue: 'Source repository',
              })}
            </p>
            <p className="text-2xs text-content-tertiary">
              {t('settings.converters_source_desc', {
                defaultValue:
                  'Converters for Revit® (RVT), IFC and DWG, published by DataDrivenConstruction.',
              })}
            </p>
          </div>
          <a
            href={DDC_REPO_URL}
            target="_blank"
            rel="noreferrer noopener"
            className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-oe-blue/30 bg-oe-blue/[0.04] px-2.5 py-1.5 text-xs font-medium text-oe-blue hover:bg-oe-blue/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
          >
            <ExternalLink size={12} />
            {t('settings.converters_open_repo', { defaultValue: 'GitHub repo' })}
          </a>
        </div>

        {isLoading && (
          <div className="space-y-2">
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-16 w-full" />
          </div>
        )}

        {!isLoading && isError && (
          <div className="rounded-lg border border-semantic-error/30 bg-semantic-error-bg px-3 py-3 text-xs text-semantic-error">
            <div className="flex items-start gap-2">
              <AlertCircle size={14} className="mt-0.5 shrink-0" />
              <div className="space-y-1">
                <div className="font-semibold">
                  {t('settings.converters_error_title', {
                    defaultValue: 'Could not check converter versions',
                  })}
                </div>
                <div className="opacity-80">
                  {t('settings.converters_error_hint', {
                    defaultValue:
                      'The backend could not reach GitHub. Installed converters still work - only the up-to-date check is unavailable.',
                  })}
                </div>
              </div>
            </div>
          </div>
        )}

        {!isLoading && !isError && data && (
          <>
            {!data.network_ok && (
              <div className="mb-3 rounded-md border border-semantic-warning/30 bg-semantic-warning-bg px-3 py-2 text-2xs text-semantic-warning">
                {t('settings.converters_offline_hint', {
                  defaultValue:
                    'GitHub is not reachable from the server right now. Showing installed-only status; the up-to-date check is skipped.',
                })}
              </div>
            )}
            <ul className="space-y-2">
              {(data.converters ?? data.results ?? []).map((c) => {
                const status: 'outdated' | 'current' | 'missing' = !c.installed
                  ? 'missing'
                  : c.is_outdated
                    ? 'outdated'
                    : 'current';
                const statusLabel =
                  status === 'missing'
                    ? t('settings.converter_status_missing', { defaultValue: 'Not installed' })
                    : status === 'outdated'
                      ? t('settings.converter_status_outdated', { defaultValue: 'Update available' })
                      : t('settings.converter_status_current', { defaultValue: 'Up to date' });
                const statusClass =
                  status === 'missing'
                    ? 'bg-surface-secondary text-content-secondary ring-1 ring-border'
                    : status === 'outdated'
                      ? 'bg-semantic-warning-bg text-semantic-warning ring-1 ring-semantic-warning/30'
                      : 'bg-semantic-success-bg text-semantic-success ring-1 ring-semantic-success/30';
                const StatusIcon = status === 'current' ? CheckCircle2 : status === 'outdated' ? AlertCircle : XCircle;
                return (
                  <li
                    key={c.id}
                    className="flex items-start gap-3 rounded-lg border border-border-light bg-surface-secondary/30 px-3.5 py-3"
                  >
                    <div className="mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-surface-tertiary text-content-secondary">
                      <Layers size={14} />
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold text-content-primary">
                          {converterName(t, c)}
                        </span>
                        {c.format_range && (
                          <span className="text-2xs text-content-tertiary">{c.format_range}</span>
                        )}
                        <span
                          className={['inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-2xs font-medium', statusClass].join(' ')}
                        >
                          <StatusIcon size={12} />
                          {statusLabel}
                        </span>
                      </div>
                      <dl className="mt-1.5 grid grid-cols-1 gap-x-4 gap-y-0.5 text-2xs text-content-tertiary sm:grid-cols-2">
                        <div className="flex items-center gap-1.5">
                          <dt className="font-medium uppercase tracking-wider">
                            {t('settings.converter_installed', { defaultValue: 'Installed' })}
                          </dt>
                          <dd className="font-mono" title={c.installed_sha ?? undefined}>
                            {c.installed ? converterVersionLabel(c.installed_version, c.latest_version) : '—'}
                          </dd>
                        </div>
                        <div className="flex items-center gap-1.5">
                          <dt className="font-medium uppercase tracking-wider">
                            {t('settings.converter_latest', { defaultValue: 'Latest' })}
                          </dt>
                          <dd className="font-mono" title={c.latest_sha ?? undefined}>
                            {c.latest_version
                              ? `${converterVersionLabel(null, c.latest_version)} · ${formatBytes(c.latest_size)}`
                              : t('settings.converter_unknown', { defaultValue: 'Unknown' })}
                          </dd>
                        </div>
                      </dl>
                    </div>
                    <div className="flex shrink-0 flex-col gap-1.5">
                      {c.html_url && (
                        <a
                          href={c.html_url}
                          target="_blank"
                          rel="noreferrer noopener"
                          className="inline-flex items-center gap-1 rounded-md border border-border-light px-2 py-1 text-2xs font-medium text-content-secondary hover:bg-surface-secondary hover:text-content-primary"
                        >
                          <ExternalLink size={12} />
                          {t('settings.converter_view_source', { defaultValue: 'GitHub' })}
                        </a>
                      )}
                      {c.download_url && (
                        <a
                          href={c.download_url}
                          target="_blank"
                          rel="noreferrer noopener"
                          download
                          className={[
                            'inline-flex items-center gap-1 rounded-md px-2 py-1 text-2xs font-medium',
                            status === 'outdated' || status === 'missing'
                              ? 'border border-oe-blue/30 bg-oe-blue/[0.04] text-oe-blue hover:bg-oe-blue/10'
                              : 'border border-border-light text-content-secondary hover:bg-surface-secondary hover:text-content-primary',
                          ].join(' ')}
                        >
                          <Package size={12} />
                          {status === 'missing'
                            ? t('settings.converter_install', { defaultValue: 'Download' })
                            : status === 'outdated'
                              ? t('settings.converter_update', { defaultValue: 'Update' })
                              : t('settings.converter_reinstall', { defaultValue: 'Re-download' })}
                        </a>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
            <p className="mt-3 text-2xs text-content-tertiary">
              {t('settings.converters_checked_at', {
                defaultValue: 'Last checked: {{when}} (cached for 6 h)',
                when: new Date(data.checked_at).toLocaleString(getIntlLocale()),
              })}
            </p>
          </>
        )}
      </CardContent>
    </Card>
    </div>
  );
}
