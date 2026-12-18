// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Provider catalogue used for "is AI configured" + active-provider detection.
 * `key` is the settings flag prefix (`<key>_api_key_set`); `match` are tokens
 * looked for in `preferred_model` to map a model preference back to a provider.
 */
export const PROVIDER_DISPLAY: ReadonlyArray<{ key: string; label: string; match: string[] }> = [
  { key: 'anthropic', label: 'Anthropic Claude', match: ['claude', 'anthropic'] },
  { key: 'openai', label: 'OpenAI', match: ['gpt', 'openai'] },
  { key: 'gemini', label: 'Google Gemini', match: ['gemini', 'google'] },
  { key: 'openrouter', label: 'OpenRouter', match: ['openrouter', 'router'] },
  { key: 'mistral', label: 'Mistral AI', match: ['mistral'] },
  { key: 'groq', label: 'Groq', match: ['groq', 'llama'] },
  { key: 'deepseek', label: 'DeepSeek', match: ['deepseek'] },
  { key: 'together', label: 'Together AI', match: ['together'] },
  { key: 'fireworks', label: 'Fireworks AI', match: ['fireworks'] },
  { key: 'perplexity', label: 'Perplexity', match: ['perplexity', 'sonar'] },
  { key: 'cohere', label: 'Cohere', match: ['cohere', 'command'] },
  { key: 'ai21', label: 'AI21 Labs', match: ['ai21', 'jamba'] },
  { key: 'xai', label: 'xAI Grok', match: ['xai', 'grok'] },
  { key: 'zhipu', label: 'Zhipu AI', match: ['zhipu', 'glm'] },
  { key: 'baidu', label: 'Baidu ERNIE', match: ['baidu', 'ernie'] },
  { key: 'yandex', label: 'Yandex GPT', match: ['yandex'] },
  { key: 'gigachat', label: 'GigaChat', match: ['gigachat'] },
  { key: 'kimi', label: 'Kimi', match: ['kimi', 'moonshot'] },
  { key: 'ollama', label: 'Ollama', match: ['ollama'] },
  { key: 'vllm', label: 'vLLM', match: ['vllm'] },
];

/** The provider that answers: the one of the preferred model when its key is set, else the first with a key, else "". */
export function activeProviderLabel(settings: object): string {
  const s = settings as Record<string, unknown>;
  const configured = PROVIDER_DISPLAY.filter((p) => s[`${p.key}_api_key_set`]);
  const preferred = String(s.preferred_model || '').toLowerCase();
  const byModel = preferred ? configured.find((p) => p.match.some((m) => preferred.includes(m))) : undefined;
  return (byModel ?? configured[0])?.label ?? '';
}
