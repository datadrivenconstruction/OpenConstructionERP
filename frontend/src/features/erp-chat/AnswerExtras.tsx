// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * What an answer offers next, the same in the dock, the document chat and the
 * full page: the choices of a clarifying question as buttons and, for an answer
 * about costs, where its numbers come from and a way into a quick estimate.
 */
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { Calculator } from 'lucide-react';

export const COST_SEARCH_TOOL = 'search_cwicr_database';

/** A price or a measured figure: data, not a choice. */
const FIGURE = /\d[\d.,]*\s*(eur|usd|gbp|chf|aed|sar|%|\/\s*(m2|m3|m|km|kg|t|hr|h|pcs?|nr|ea))/i;

/**
 * The choices of a clarifying question: two to five numbered lines that end the
 * answer, after a question and without figures. A numbered list of results is
 * never turned into buttons, and the answer itself is never cut.
 */
export function answerOptions(text: string): string[] {
  const lines = text.trimEnd().split('\n');
  const options: string[] = [];
  let i = lines.length - 1;
  for (; i >= 0; i -= 1) {
    const line = lines[i]!.trim();
    if (!line) continue;
    const item = /^\d+[.)]\s+(.+)/.exec(line);
    if (!item) break;
    options.unshift(item[1]!.replace(/\*\*/g, '').trim());
  }
  const asks = /[?\u061F\uFF1F;]/.test(lines.slice(0, i + 1).join('\n'));
  if (!asks || options.length < 2 || options.length > 5) return [];
  return options.some((o) => FIGURE.test(o) || /:\s*[€$£]?\s*\d/.test(o)) ? [] : options;
}

export function AnswerExtras({
  text,
  question,
  costBased,
  onPick,
}: {
  text: string;
  /** What the person asked; carried into the quick estimate. */
  question?: string;
  /** The answer drew on the cost database. */
  costBased: boolean;
  /** Set on the latest answer only: picks a choice of its question. */
  onPick?: (option: string) => void;
}) {
  const { t } = useTranslation();
  const options = useMemo(() => (onPick ? answerOptions(text) : []), [text, onPick]);
  if (!text || (options.length === 0 && !costBased)) return null;
  return (
    <div className="mt-2 flex flex-col items-start gap-2" data-testid="answer-extras">
      {options.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {options.map((option) => (
            <button
              key={option}
              type="button"
              onClick={() => onPick?.(option)}
              className="rounded-full border border-oe-blue/40 px-3 py-1 text-start text-xs font-medium text-oe-blue hover:bg-oe-blue/10"
            >
              {option}
            </button>
          ))}
        </div>
      )}
      {costBased && (
        <>
          <p className="text-2xs text-content-tertiary">
            {t('ai.advisor_trust_produced', {
              defaultValue: 'Drawn from your CWICR cost database plus AI - verify before you commit a number.',
            })}
          </p>
          {question && (
            <Link
              to={`/ai-estimate?tab=text&q=${encodeURIComponent(question)}`}
              className="inline-flex items-center gap-1.5 rounded-full border border-border-light px-3 py-1 text-xs font-medium text-content-secondary hover:border-oe-blue hover:text-oe-blue"
            >
              <Calculator size={14} aria-hidden />
              {t('ai.advisor_use_in_estimate', { defaultValue: 'Use in Quick Estimate' })}
            </Link>
          )}
        </>
      )}
    </div>
  );
}

/** The person's message an answer at `index` replies to. */
export function questionBefore(messages: readonly { role: string; content: string }[], index: number): string | undefined {
  for (let i = index - 1; i >= 0; i -= 1) if (messages[i]!.role === 'user') return messages[i]!.content;
  return undefined;
}

/** Whether an answer looked something up in the cost database. */
export function usedCostSearch(toolCalls: readonly { name: string }[] | undefined): boolean {
  return Boolean(toolCalls?.some((c) => c.name === COST_SEARCH_TOOL));
}
