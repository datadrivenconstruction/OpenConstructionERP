//! Python's `Decimal` where a discount factor is kept with 40 digits, which `Num` does not hold: half to
//! even at the precision asked for. Trailing zeros are not kept as Python keeps them, the value is.

use std::cmp::Ordering;

use oe_core::Stop;
use sqlx::{
    Decode, Postgres, Type,
    error::BoxDynError,
    postgres::{PgTypeInfo, PgValueRef},
};

const BASE: u64 = 1_000_000_000;
/// The precision of Python's default context.
pub const USUAL: usize = 28;
/// The precision the module sets for compounding and discounting.
pub const LONG: usize = 40;

/// `limbs * 10^exponent`, the lowest nine digits first and no empty limb at the top.
#[derive(Debug, Clone, Default)]
pub struct Wide {
    negative: bool,
    limbs: Vec<u32>,
    exponent: i32,
}

fn trim(mut limbs: Vec<u32>) -> Vec<u32> {
    while limbs.last() == Some(&0) {
        limbs.pop();
    }
    limbs
}

fn order(a: &[u32], b: &[u32]) -> Ordering {
    a.len().cmp(&b.len()).then_with(|| a.iter().rev().cmp(b.iter().rev()))
}

fn times_small(a: &[u32], factor: u32) -> Vec<u32> {
    let mut carry = 0;
    let mut out = Vec::with_capacity(a.len() + 1);
    for &limb in a {
        carry += u64::from(limb) * u64::from(factor);
        out.push((carry % BASE) as u32);
        carry /= BASE;
    }
    out.push(carry as u32);
    trim(out)
}

/// The quotient by one limb and what is left.
fn over_small(a: &[u32], divisor: u32) -> (Vec<u32>, u32) {
    let mut rest = 0;
    let mut out = vec![0; a.len()];
    for (at, &limb) in a.iter().enumerate().rev() {
        let value = rest * BASE + u64::from(limb);
        out[at] = (value / u64::from(divisor)) as u32;
        rest = value % u64::from(divisor);
    }
    (trim(out), rest as u32)
}

/// `a * 10^places`
fn raise(a: &[u32], places: usize) -> Vec<u32> {
    if a.is_empty() {
        return Vec::new();
    }
    let mut out = vec![0; places / 9];
    out.extend(times_small(a, 10u32.pow((places % 9) as u32)));
    out
}

fn digits(a: &[u32]) -> usize {
    a.last().map_or(0, |top| (a.len() - 1) * 9 + top.ilog10() as usize + 1)
}

fn sum(a: &[u32], b: &[u32]) -> Vec<u32> {
    let mut carry = 0;
    let mut out = Vec::with_capacity(a.len().max(b.len()) + 1);
    for at in 0..a.len().max(b.len()) {
        carry += u64::from(a.get(at).copied().unwrap_or(0)) + u64::from(b.get(at).copied().unwrap_or(0));
        out.push((carry % BASE) as u32);
        carry /= BASE;
    }
    out.push(carry as u32);
    trim(out)
}

/// `a - b`, where `a` is not the smaller one.
fn difference(a: &[u32], b: &[u32]) -> Vec<u32> {
    let mut borrow = 0;
    let mut out = Vec::with_capacity(a.len());
    for (at, &limb) in a.iter().enumerate() {
        let take = u64::from(b.get(at).copied().unwrap_or(0)) + borrow;
        borrow = u64::from(u64::from(limb) < take);
        out.push((u64::from(limb) + borrow * BASE - take) as u32);
    }
    trim(out)
}

fn product(a: &[u32], b: &[u32]) -> Vec<u32> {
    let mut out = vec![0u32; a.len() + b.len()];
    for (at, &x) in a.iter().enumerate() {
        let mut carry = 0;
        for (next, &y) in b.iter().enumerate() {
            let value = u64::from(out[at + next]) + u64::from(x) * u64::from(y) + carry;
            out[at + next] = (value % BASE) as u32;
            carry = value / BASE;
        }
        out[at + b.len()] = carry as u32;
    }
    trim(out)
}

/// The whole quotient and whether something is left (Knuth, algorithm D). `b` is not zero.
fn quotient(a: &[u32], b: &[u32]) -> (Vec<u32>, bool) {
    if order(a, b) == Ordering::Less {
        return (Vec::new(), !a.is_empty());
    }
    if let [only] = b {
        let (found, rest) = over_small(a, *only);
        return (found, rest != 0);
    }
    let n = b.len();
    // So large a first limb that an estimate is at most two too high.
    let scale = (BASE / (u64::from(b[n - 1]) + 1)) as u32;
    let b = times_small(b, scale);
    let mut a = times_small(a, scale);
    a.push(0);
    let (first, second) = (u64::from(b[n - 1]), u64::from(b[n - 2]));
    let mut out = vec![0; a.len() - n];
    for at in (0..a.len() - n).rev() {
        let top = u64::from(a[at + n]) * BASE + u64::from(a[at + n - 1]);
        let (mut guess, mut rest) = (top / first, top % first);
        while guess >= BASE || guess * second > rest * BASE + u64::from(a[at + n - 2]) {
            guess -= 1;
            rest += first;
            if rest >= BASE {
                break;
            }
        }
        let (mut carry, mut borrow) = (0, 0);
        for (next, &limb) in b.iter().chain(&[0]).enumerate() {
            let value = guess * u64::from(limb) + carry;
            carry = value / BASE;
            let take = value % BASE + borrow;
            let held = u64::from(a[at + next]);
            borrow = u64::from(held < take);
            a[at + next] = (held + borrow * BASE - take) as u32;
        }
        if borrow == 1 {
            guess -= 1;
            let mut carry = 0;
            for (next, &limb) in b.iter().chain(&[0]).enumerate() {
                let value = u64::from(a[at + next]) + u64::from(limb) + carry;
                a[at + next] = (value % BASE) as u32;
                carry = value / BASE;
            }
        }
        out[at] = guess as u32;
    }
    (trim(out), a.iter().any(|&limb| limb != 0))
}

impl Wide {
    #[must_use]
    pub fn whole(value: u32) -> Self {
        Self { negative: false, limbs: times_small(&[value % BASE as u32, value / BASE as u32], 1), exponent: 0 }
    }

    /// The text of a `NUMERIC` column.
    #[must_use]
    pub fn read(text: &str) -> Option<Self> {
        let bare = text.strip_prefix('-').unwrap_or(text);
        let (whole, part) = bare.split_once('.').unwrap_or((bare, ""));
        let plain = |text: &str| text.bytes().all(|b| b.is_ascii_digit());
        if whole.is_empty() || !plain(whole) || !plain(part) {
            return None;
        }
        let all = format!("{whole}{part}");
        let limbs = all.as_bytes().rchunks(9).map(|nine| nine.iter().fold(0, |sum, b| sum * 10 + u32::from(b - b'0')));
        Some(Self { negative: bare != text, limbs: trim(limbs.collect()), exponent: -i32::try_from(part.len()).ok()? })
    }

    #[must_use]
    pub fn is_zero(&self) -> bool {
        self.limbs.is_empty()
    }

    #[must_use]
    pub fn is_negative(&self) -> bool {
        self.negative && !self.is_zero()
    }

    #[must_use]
    pub fn is_positive(&self) -> bool {
        !self.negative && !self.is_zero()
    }

    /// Without the last `places` digits.
    fn drop(&self, places: usize, half_up: bool) -> Self {
        let exponent = self.exponent + places as i32;
        // The digit that decides, and whether anything follows it.
        let (upper, more) = self.cut(places - 1);
        let (mut limbs, digit) = over_small(&upper, 10);
        let odd = limbs.first().is_some_and(|limb| limb % 2 == 1);
        if digit > 5 || digit == 5 && (half_up || more || odd) {
            limbs = sum(&limbs, &[1]);
        }
        Self { negative: self.negative, limbs, exponent }
    }

    /// The digits above the last `places` ones, and whether those are not all zero.
    fn cut(&self, places: usize) -> (Vec<u32>, bool) {
        let (low, high) = self.limbs.split_at((places / 9).min(self.limbs.len()));
        let (upper, rest) = over_small(high, 10u32.pow((places % 9) as u32));
        (upper, rest != 0 || low.iter().any(|&limb| limb != 0))
    }

    /// Round to a precision.
    fn fit(mut self, precision: usize) -> Self {
        while digits(&self.limbs) > precision {
            self = self.drop(digits(&self.limbs) - precision, false);
        }
        self
    }

    #[must_use]
    pub fn minus_sign(&self) -> Self {
        Self { negative: !self.negative, ..self.clone() }
    }

    /// The exact sum.
    fn with(&self, other: &Self) -> Self {
        let exponent = self.exponent.min(other.exponent);
        let a = raise(&self.limbs, (self.exponent - exponent) as usize);
        let b = raise(&other.limbs, (other.exponent - exponent) as usize);
        if self.negative == other.negative {
            return Self { negative: self.negative, limbs: sum(&a, &b), exponent };
        }
        match order(&a, &b) {
            Ordering::Equal => Self { negative: false, limbs: Vec::new(), exponent },
            Ordering::Greater => Self { negative: self.negative, limbs: difference(&a, &b), exponent },
            Ordering::Less => Self { negative: other.negative, limbs: difference(&b, &a), exponent },
        }
    }

    #[must_use]
    pub fn plus(&self, other: &Self, precision: usize) -> Self {
        self.with(other).fit(precision)
    }

    #[must_use]
    pub fn minus(&self, other: &Self, precision: usize) -> Self {
        self.plus(&other.minus_sign(), precision)
    }

    #[must_use]
    pub fn times(&self, other: &Self, precision: usize) -> Self {
        Self {
            negative: self.negative != other.negative,
            limbs: product(&self.limbs, &other.limbs),
            exponent: self.exponent + other.exponent,
        }
        .fit(precision)
    }

    /// The divisor is not zero.
    pub fn over(&self, divisor: &Self, precision: usize) -> Result<Self, Stop> {
        if divisor.is_zero() {
            return Err(Stop::Forward("a division by zero"));
        }
        let negative = self.negative != divisor.negative;
        if self.is_zero() {
            return Ok(Self { negative, limbs: Vec::new(), exponent: 0 });
        }
        let places = (precision + 1 + digits(&divisor.limbs)).saturating_sub(digits(&self.limbs));
        let (mut limbs, rest) = quotient(&raise(&self.limbs, places), &divisor.limbs);
        if rest && limbs.first().is_some_and(|limb| limb % 5 == 0) {
            // More follows, so this is no exact half and no exact ten.
            limbs = sum(&limbs, &[1]);
        }
        Ok(Self { negative, limbs, exponent: self.exponent - places as i32 - divisor.exponent }.fit(precision))
    }

    /// `self ** exponent` as libmpdec does it: a few digits more on the way, rounded at the end.
    #[must_use]
    pub fn power(&self, exponent: u32, precision: usize) -> Self {
        if exponent == 0 {
            return Self::whole(1);
        }
        let working = precision + exponent.ilog10() as usize + 1 + 2;
        let mut found = self.clone();
        for bit in (0..exponent.ilog2()).rev() {
            found = found.times(&found, working);
            if exponent >> bit & 1 == 1 {
                found = found.times(self, working);
            }
        }
        found.fit(precision)
    }

    #[must_use]
    pub fn compare(&self, other: &Self) -> Ordering {
        let apart = self.with(&other.minus_sign());
        if apart.is_zero() {
            Ordering::Equal
        } else if apart.negative {
            Ordering::Less
        } else {
            Ordering::Greater
        }
    }

    /// `quantize` of the default context, which refuses a result of more digits than it has.
    pub fn round(&self, places: u32, half_up: bool) -> Result<Self, Stop> {
        let exponent = -(places as i32);
        let value = if self.exponent < exponent {
            self.drop((exponent - self.exponent) as usize, half_up)
        } else {
            let limbs = raise(&self.limbs, (self.exponent - exponent) as usize);
            Self { negative: self.negative, limbs, exponent }
        };
        if digits(&value.limbs) > USUAL {
            return Err(Stop::Forward("an amount with more digits than Python rounds"));
        }
        Ok(value)
    }

    /// `format(value.normalize(), "f")`
    #[must_use]
    pub fn shortest(&self) -> String {
        let mut value = self.clone().fit(USUAL);
        while !value.is_zero() {
            let (limbs, last) = over_small(&value.limbs, 10);
            if last != 0 {
                break;
            }
            value = Self { negative: value.negative, limbs, exponent: value.exponent + 1 };
        }
        if value.is_zero() {
            value.exponent = 0;
        }
        value.text()
    }

    /// `format(value, "f")`
    #[must_use]
    pub fn text(&self) -> String {
        let mut shown = String::new();
        for limb in self.limbs.iter().rev() {
            let part = if shown.is_empty() { limb.to_string() } else { format!("{limb:09}") };
            shown.push_str(&part);
        }
        if shown.is_empty() {
            shown.push('0');
        } else {
            shown.extend(std::iter::repeat_n('0', usize::try_from(self.exponent).unwrap_or(0)));
        }
        let places = usize::try_from(-self.exponent).unwrap_or(0);
        if places > 0 {
            shown = format!("{shown:0>width$}", width = places + 1);
            shown.insert(shown.len() - places, '.');
        }
        if self.negative { format!("-{shown}") } else { shown }
    }
}

impl Type<Postgres> for Wide {
    fn type_info() -> PgTypeInfo {
        <str as Type<Postgres>>::type_info()
    }

    fn compatible(ty: &PgTypeInfo) -> bool {
        <str as Type<Postgres>>::compatible(ty)
    }
}

impl<'r> Decode<'r, Postgres> for Wide {
    fn decode(value: PgValueRef<'r>) -> Result<Self, BoxDynError> {
        Self::read(<&str as Decode<Postgres>>::decode(value)?).ok_or_else(|| "a number of another form".into())
    }
}
