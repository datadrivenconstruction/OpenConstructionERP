import { usePreferencesStore } from '@/stores/usePreferencesStore';
import { afterEach, describe, expect, it } from 'vitest';
import { taxAmount, taxesComplete, taxesText, wireRate } from './salesTaxes';

const GST = { code: 'GST', label: 'GST', rate: '5' };
const QST = { code: 'QST_QC', label: 'QST', rate: '9.975' };

afterEach(() => usePreferencesStore.setState({ numberLocale: 'auto' }));

describe('sales taxes', () => {
  it('charges each tax on the net and rounds it alone', () => {
    expect(taxAmount('8425.28', GST.rate, 2)).toBe('421.26');
    expect(taxAmount('8425.28', QST.rate, 2)).toBe('840.42');
    expect(taxAmount('8425.28', '14.975', 2)).toBe('1261.69');
  });

  it('rounds half up and follows the currency', () => {
    expect(taxAmount('0.10', '5', 2)).toBe('0.01');
    expect(taxAmount('1010', '5', 0)).toBe('51');
    expect(taxAmount('0', '5', 2)).toBe('0.00');
  });

  it('reads a comma rate and refuses what is not a rate', () => {
    expect(wireRate('9,975')).toBe('9.975');
    for (const bad of ['', '-1', '101', '5%', '1.23456']) expect(wireRate(bad)).toBeNull();
  });

  it('asks for a name only when there are several taxes', () => {
    expect(taxesComplete([{ ...GST, label: '' }])).toBe(true);
    expect(taxesComplete([GST, { ...QST, label: '' }])).toBe(false);
    expect(taxesComplete([GST, { ...QST, label: 'gst' }])).toBe(false);
    expect(taxesComplete([GST, QST])).toBe(true);
    expect(taxesText([GST, QST])).toBe('GST 5% + QST 9.975%');
  });

  it('writes the rates in the number format of the reader', () => {
    usePreferencesStore.setState({ numberLocale: 'fr-FR' });
    expect(taxesText([GST, { ...QST, rate: '9.9750' }]).replace(/\s/g, ' ')).toBe('GST 5 % + QST 9,975 %');
  });
});
