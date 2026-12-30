//! The arithmetic of Python's `decimal` in its default context: 28 significant digits, half even.
//!
//! The parity figures and the quote ranking divide and take roots, so the last digit of every
//! intermediate result decides what is shown. A coefficient stays below `10^28`.

use std::cmp::Ordering;

use oe_core::{Money, Stop};
use rust_decimal::Decimal;

const PREC: u32 = 28;
const LIMIT: u128 = 10u128.pow(PREC);
const LIMB: u128 = 10u128.pow(14);
/// The longest coefficient that two aligned operands are given before the sum is rounded.
const WIDE: u32 = 38;

#[derive(Debug, Clone, Copy)]
pub(crate) struct Dec {
    neg: bool,
    c: u128,
    e: i32,
}

#[derive(Clone, Copy, PartialEq)]
pub(crate) enum Half {
    Even,
    Up,
}

fn beyond() -> Stop {
    Stop::Forward("an amount outside the range of this server")
}

fn digits(c: u128) -> u32 {
    c.checked_ilog10().map_or(1, |power| power + 1)
}

/// `c` without its last `drop` digits, rounded; `sticky` says that something followed them.
fn dropped(c: u128, drop: u32, sticky: bool, half: Half) -> u128 {
    if drop == 0 {
        return c;
    }
    let Some(step) = 10u128.checked_pow(drop) else { return 0 };
    let (q, r, middle) = (c / step, c % step, step / 2);
    let up = r > middle || (r == middle && (sticky || half == Half::Up || q % 2 == 1));
    q + u128::from(up)
}

fn fixed(neg: bool, c: u128, e: i32, sticky: bool) -> Dec {
    let drop = digits(c).saturating_sub(PREC);
    let mut q = dropped(c, drop, sticky, Half::Even);
    let mut e = e + drop.cast_signed();
    if q == LIMIT {
        q /= 10;
        e += 1;
    }
    Dec { neg, c: q, e }
}

impl Dec {
    pub(crate) const ZERO: Self = Self::int(0);

    pub(crate) const fn int(value: u64) -> Self {
        Self { neg: false, c: value as u128, e: 0 }
    }

    pub(crate) fn money(value: Money) -> Result<Self, Stop> {
        let c = value.0.mantissa().unsigned_abs();
        if c >= LIMIT {
            return Err(beyond());
        }
        Ok(Self { neg: value.0.is_sign_negative() && c != 0, c, e: -value.0.scale().cast_signed() })
    }

    /// A plain number as text. Python reads more spellings; those are left to it.
    pub(crate) fn parse(text: &str) -> Result<Self, Stop> {
        let (neg, plain) = match text.as_bytes().first() {
            Some(b'-') => (true, &text[1..]),
            Some(b'+') => (false, &text[1..]),
            _ => (false, text),
        };
        let (whole, part) = plain.split_once('.').unwrap_or((plain, ""));
        let mut all = whole.bytes().chain(part.bytes()).peekable();
        if all.peek().is_none() {
            return Err(beyond());
        }
        let mut c: u128 = 0;
        for byte in all {
            if !byte.is_ascii_digit() {
                return Err(beyond());
            }
            c = c * 10 + u128::from(byte - b'0');
            if c >= LIMIT {
                return Err(beyond());
            }
        }
        let scale = u32::try_from(part.len()).ok().filter(|scale| *scale <= PREC).ok_or_else(beyond)?;
        if neg && c == 0 {
            return Err(beyond());
        }
        Ok(Self { neg, c, e: -scale.cast_signed() })
    }

    pub(crate) fn is_zero(self) -> bool {
        self.c == 0
    }

    pub(crate) fn positive(self) -> bool {
        !self.neg && self.c != 0
    }

    pub(crate) fn negative(self) -> bool {
        self.neg && self.c != 0
    }

    pub(crate) fn abs(self) -> Self {
        Self { neg: false, ..self }
    }

    fn opposite(self) -> Self {
        Self { neg: !self.neg, ..self }
    }

    pub(crate) fn add(self, other: Self) -> Self {
        let (a, b) = if self.e >= other.e { (self, other) } else { (other, self) };
        let apart = (a.e - b.e).unsigned_abs();
        if a.c == 0 {
            return Self { neg: b.neg && (b.c != 0 || a.neg), ..b };
        }
        if b.c == 0 {
            let pad = apart.min(PREC - digits(a.c));
            return Self { neg: a.neg, c: a.c * 10u128.pow(pad), e: a.e - pad.cast_signed() };
        }
        let pad = apart.min(WIDE - digits(a.c));
        let high = a.c * 10u128.pow(pad);
        let (low, sticky) = match 10u128.checked_pow(apart - pad) {
            Some(step) => (b.c / step, !b.c.is_multiple_of(step)),
            None => (0, true),
        };
        let e = a.e - pad.cast_signed();
        if a.neg == b.neg {
            return fixed(a.neg, high + low, e, sticky);
        }
        match high.cmp(&low) {
            Ordering::Greater => fixed(a.neg, high - low - u128::from(sticky), e, sticky),
            Ordering::Less => fixed(b.neg, low - high, e, sticky),
            Ordering::Equal => Self { neg: false, c: 0, e },
        }
    }

    pub(crate) fn sub(self, other: Self) -> Self {
        self.add(other.opposite())
    }

    pub(crate) fn mul(self, other: Self) -> Self {
        let neg = self.neg != other.neg;
        let e = self.e + other.e;
        let (a1, a0, b1, b0) = (self.c / LIMB, self.c % LIMB, other.c / LIMB, other.c % LIMB);
        let middle = a1 * b0 + a0 * b1;
        let low = a0 * b0 + (middle % LIMB) * LIMB;
        let high = a1 * b1 + middle / LIMB + low / LIMIT;
        let low = low % LIMIT;
        if high == 0 {
            return fixed(neg, low, e, false);
        }
        // The product is `high * 10^28 + low`; keep its 28 leading digits.
        let drop = digits(high);
        let step = 10u128.pow(drop);
        let mut q = high * 10u128.pow(PREC - drop) + low / step;
        let (r, middle) = (low % step, step / 2);
        q += u128::from(r > middle || (r == middle && q % 2 == 1));
        let mut e = e + drop.cast_signed();
        if q == LIMIT {
            q /= 10;
            e += 1;
        }
        Self { neg, c: q, e }
    }

    pub(crate) fn div(self, other: Self) -> Result<Self, Stop> {
        if other.c == 0 {
            return Err(beyond());
        }
        let neg = self.neg != other.neg;
        let ideal = self.e - other.e;
        if self.c == 0 {
            return Ok(Self { neg, c: 0, e: ideal });
        }
        let shift = digits(other.c) + PREC + 1 - digits(self.c);
        let (mut q, mut r) = (self.c / other.c, self.c % other.c);
        for _ in 0..shift {
            r *= 10;
            q = q * 10 + r / other.c;
            r %= other.c;
        }
        let mut e = ideal - shift.cast_signed();
        if r != 0 {
            q += u128::from(q.is_multiple_of(5));
        } else {
            while e < ideal && q.is_multiple_of(10) {
                q /= 10;
                e += 1;
            }
        }
        Ok(fixed(neg, q, e, false))
    }

    /// The square root of a number that is not negative, rounded half even to 28 digits.
    pub(crate) fn sqrt(self) -> Self {
        if self.c == 0 || self.neg {
            return Self::ZERO;
        }
        let (mut c, mut e) = (self.c, self.e);
        if e % 2 != 0 {
            c *= 10;
            e -= 1;
        }
        let mut pairs = digits(c).div_ceil(2);
        let (mut root, mut rest) = (0u128, 0u128);
        let mut e = e / 2;
        while pairs > 0 || root < LIMIT {
            let pair = if pairs > 0 {
                pairs -= 1;
                c / 10u128.pow(2 * pairs) % 100
            } else {
                e -= 1;
                0
            };
            rest = rest * 100 + pair;
            let mut digit = 9;
            while (20 * root + digit) * digit > rest {
                digit -= 1;
            }
            rest -= (20 * root + digit) * digit;
            root = root * 10 + digit;
        }
        fixed(false, root, e, rest != 0)
    }

    pub(crate) fn quantize(self, places: u32, half: Half) -> Result<Self, Stop> {
        let target = -places.cast_signed();
        if self.e >= target {
            let pad = (self.e - target).unsigned_abs();
            if self.c != 0 && digits(self.c) + pad > PREC {
                return Err(beyond());
            }
            let c = if self.c == 0 { 0 } else { self.c * 10u128.pow(pad) };
            return Ok(Self { neg: self.neg, c, e: target });
        }
        let drop = (target - self.e).unsigned_abs();
        Ok(Self { neg: self.neg, c: dropped(self.c, drop, false, half), e: target })
    }

    /// The order of the values, whatever their trailing zeros.
    pub(crate) fn order(self, other: Self) -> Ordering {
        let apart = self.sub(other);
        if apart.c == 0 {
            Ordering::Equal
        } else if apart.neg {
            Ordering::Less
        } else {
            Ordering::Greater
        }
    }

    pub(crate) fn above(self, other: Self) -> bool {
        self.order(other) == Ordering::Greater
    }

    pub(crate) fn below(self, other: Self) -> bool {
        self.order(other) == Ordering::Less
    }

    /// The same number as an amount of the answer, with its trailing zeros.
    pub(crate) fn shown(self) -> Result<Money, Stop> {
        let (c, scale) = if self.e > 0 {
            let step = 10u128.checked_pow(self.e.unsigned_abs()).ok_or_else(beyond)?;
            (self.c.checked_mul(step).ok_or_else(beyond)?, 0)
        } else {
            (self.c, self.e.unsigned_abs())
        };
        let c = i128::try_from(c).map_err(|_| beyond())?;
        let mut value = Decimal::try_from_i128_with_scale(c, scale).map_err(|_| beyond())?;
        value.set_sign_negative(self.neg);
        Ok(Money(value))
    }

    /// Rounded and shown: Python's `value.quantize(..)`.
    pub(crate) fn rounded(self, places: u32, half: Half) -> Result<Money, Stop> {
        self.quantize(places, half)?.shown()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Python's `format(value, "f")`.
    fn plain(value: Dec) -> String {
        let mut text = value.c.to_string();
        if value.e >= 0 {
            text.push_str(&"0".repeat(value.e.unsigned_abs() as usize));
        } else {
            let scale = value.e.unsigned_abs() as usize;
            text = format!("{text:0>width$}", width = scale + 1);
            text.insert(text.len() - scale, '.');
        }
        if value.neg { format!("-{text}") } else { text }
    }

    fn read(text: &str) -> Dec {
        Dec::parse(text).expect("a plain number")
    }

    // Every expected value is what CPython's `decimal` gives.
    #[test]
    fn as_python_computes() {
        for (op, left, right, expected) in [
            ("div", "1234567.8901", "3", "411522.6300333333333333333333"),
            ("div", "100", "8", "12.5"),
            ("div", "2.50", "0.0001", "25000"),
            ("div", "2", "3", "0.6666666666666666666666666667"),
            ("div", "33.33333333333333333333333333", "7.000", "4.761904761904761904761904761"),
            ("mul", "66.66666666666666666666666667", "66.66666666666666666666666667", "4444.444444444444444444444445"),
            ("mul", "33.33333333333333333333333333", "33.33333333333333333333333333", "1111.111111111111111111111111"),
            (
                "mul",
                "9999999999999999999999999999",
                "9999999999999999999999999999",
                "99999999999999999999999999980000000000000000000000000000",
            ),
            ("add", "33.33333333333333333333333333", "0.0001", "33.33343333333333333333333333"),
            ("add", "0.000000000000000000000000001", "12345678.9", "12345678.90000000000000000000"),
            ("sub", "100000000", "0.000000000000000000000000001", "100000000.0000000000000000000"),
            ("sub", "33.33333333333333333333333333", "100", "-66.66666666666666666666666667"),
        ] {
            let (left, right) = (read(left), read(right));
            let found = match op {
                "add" => left.add(right),
                "sub" => left.sub(right),
                "mul" => left.mul(right),
                _ => left.div(right).expect("a divisor"),
            };
            assert_eq!(plain(found), expected, "{op}");
        }
    }

    #[test]
    fn roots() {
        let bare = |text: String| match text.contains('.') {
            true => text.trim_end_matches('0').trim_end_matches('.').to_owned(),
            false => text,
        };
        for (value, expected) in [
            ("2", "1.414213562373095048801688724"),
            ("1089.0000", "33.00"),
            ("0.00000002", "0.0001414213562373095048801688724"),
            ("622.2222222222222222222222222", "24.94438257849294257055832488"),
            ("1234567890123456.78", "35136418.28820144240286429591"),
            ("152415.78750190521", "390.4046458508213116625483485"),
        ] {
            assert_eq!(bare(plain(read(value).sqrt())), bare(expected.to_owned()), "{value}");
        }
    }

    #[test]
    fn rounding() {
        for (value, half, expected) in
            [("2.345", Half::Even, "2.34"), ("2.345", Half::Up, "2.35"), ("-0.001", Half::Up, "-0.00")]
        {
            assert_eq!(plain(read(value).quantize(2, half).expect("in range")), expected);
        }
    }
}
