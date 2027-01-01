//! Python's `Decimal` for amounts that are calculated here: 28 digits, half to even, trailing zeros kept.
//! What does not fit is an error, and Python answers.

use std::{cmp::Ordering, fmt};

use serde::{Serialize, Serializer};
use sqlx::{
    Decode, Postgres, Type,
    error::BoxDynError,
    postgres::{PgTypeInfo, PgValueRef},
};

use crate::{Stop, stored::plain, text::py_strip};

/// `digits / 10^scale`. A zero can be negative, as in Python.
#[derive(Debug, Clone, Copy)]
pub struct Num {
    negative: bool,
    digits: u128,
    scale: u32,
}

impl Default for Num {
    fn default() -> Self {
        Self::ZERO
    }
}

const TOO_LONG: Stop = Stop::Forward("a number with more digits than are kept here");
/// The precision of Python's default context.
const PRECISION: u32 = 28;
const LIMIT: u128 = 10u128.pow(PRECISION);

fn power(exponent: u32) -> Result<u128, Stop> {
    10u128.checked_pow(exponent).ok_or(TOO_LONG)
}

/// What a text that is no plain number means to Python.
fn not_plain<T>(text: &str) -> Result<Option<T>, Stop> {
    // Python reads "1_000" and digits of other scripts as numbers.
    if text.contains('_') || text.chars().any(|c| !c.is_ascii() && c.is_numeric()) {
        return Err(Stop::Forward("a number in another spelling"));
    }
    Ok(None)
}

/// Sign, whole part, fraction and exponent of a plain number.
fn parts(text: &str) -> Option<(bool, &str, &str, i32)> {
    let (negative, rest) = match text.as_bytes().first()? {
        b'-' => (true, &text[1..]),
        b'+' => (false, &text[1..]),
        _ => (false, text),
    };
    let (number, exponent) = match rest.split_once(['e', 'E']) {
        Some((number, exponent)) => {
            let bare = exponent.strip_prefix(['+', '-']).unwrap_or(exponent);
            let plain = (1..=6).contains(&bare.len()) && bare.bytes().all(|b| b.is_ascii_digit());
            (number, plain.then(|| exponent.parse().ok())??)
        }
        None => (rest, 0),
    };
    let (whole, fraction) = number.split_once('.').unwrap_or((number, ""));
    let digits = |text: &str| text.bytes().all(|b| b.is_ascii_digit());
    (digits(whole) && digits(fraction) && !(whole.is_empty() && fraction.is_empty()))
        .then_some((negative, whole, fraction, exponent))
}

impl Num {
    pub const ZERO: Self = Self::new(0, 0);
    pub const ONE: Self = Self::new(1, 0);
    pub const HUNDRED: Self = Self::new(100, 0);

    #[must_use]
    pub const fn new(digits: u128, scale: u32) -> Self {
        Self { negative: false, digits, scale }
    }

    /// `Decimal(text.strip())`, or `None` for what is no finite number.
    pub fn read(text: &str) -> Result<Option<Self>, Stop> {
        let text = py_strip(text);
        let Some((negative, whole, fraction, exponent)) = parts(text) else { return not_plain(text) };
        let mut digits: u128 = 0;
        for digit in whole.bytes().chain(fraction.bytes()) {
            let grown = digits.checked_mul(10).and_then(|digits| digits.checked_add(u128::from(digit - b'0')));
            digits = grown.ok_or(TOO_LONG)?;
        }
        let scale = i64::try_from(fraction.len()).map_err(|_| TOO_LONG)? - i64::from(exponent);
        // A positive exponent has a spelling of its own in Python.
        let scale = u32::try_from(scale).ok().filter(|scale| *scale <= 60).ok_or(TOO_LONG)?;
        Ok(Some(Self { negative, digits, scale }))
    }

    /// `Decimal(repr(value))`.
    pub fn of_float(value: f64) -> Result<Self, Stop> {
        Self::read(&format!("{value:?}"))?.ok_or(TOO_LONG)
    }

    /// How many decimals it is written with.
    #[must_use]
    pub const fn places(self) -> u32 {
        self.scale
    }

    #[must_use]
    pub fn is_zero(self) -> bool {
        self.digits == 0
    }

    #[must_use]
    pub fn is_negative(self) -> bool {
        self.negative && self.digits != 0
    }

    #[must_use]
    pub fn is_positive(self) -> bool {
        !self.negative && self.digits != 0
    }

    #[must_use]
    pub fn abs(self) -> Self {
        Self { negative: false, ..self }
    }

    /// Drop `places` decimals. `half_up` rounds a half away from zero, else to the even digit.
    fn drop(self, places: u32, half_up: bool) -> Self {
        let scale = self.scale.saturating_sub(places);
        let Some(unit) = 10u128.checked_pow(places) else { return Self { digits: 0, scale, ..self } };
        let (kept, rest) = (self.digits / unit, self.digits % unit);
        let up = match rest.cmp(&(unit - rest)) {
            Ordering::Less => false,
            Ordering::Equal => places > 0 && (half_up || kept % 2 == 1),
            Ordering::Greater => true,
        };
        Self { digits: kept + u128::from(up), scale, ..self }
    }

    /// Round to the precision of the context.
    fn fit(mut self) -> Result<Self, Stop> {
        while self.digits >= LIMIT {
            let extra = (self.digits.ilog10() + 1).saturating_sub(PRECISION);
            if extra > self.scale {
                return Err(TOO_LONG);
            }
            self = self.drop(extra, false);
        }
        Ok(self)
    }

    fn at_scale(self, scale: u32) -> Result<u128, Stop> {
        self.digits.checked_mul(power(scale - self.scale)?).ok_or(TOO_LONG)
    }

    pub fn times(self, other: Self) -> Result<Self, Stop> {
        let Some(digits) = self.digits.checked_mul(other.digits) else { return self.times_long(other) };
        Self { negative: self.negative != other.negative, digits, scale: self.scale + other.scale }.fit()
    }

    /// A product of more digits than an integer holds, in halves of 14 digits as on paper.
    fn times_long(self, other: Self) -> Result<Self, Stop> {
        const HALF: u128 = 10u128.pow(PRECISION / 2);
        if self.digits >= LIMIT || other.digits >= LIMIT {
            return Err(TOO_LONG);
        }
        let (a, b) = (self.digits / HALF, self.digits % HALF);
        let (c, d) = (other.digits / HALF, other.digits % HALF);
        let middle = a * d + b * c;
        let low = middle % HALF * HALF + b * d;
        let (high, low) = (a * c + middle / HALF + low / LIMIT, low % LIMIT);
        // `high` is not zero here, so all its digits and the first ones of `low` are kept.
        let extra = high.ilog10() + 1;
        let scale = (self.scale + other.scale).checked_sub(extra).ok_or(TOO_LONG)?;
        let (unit, rest) = (power(extra)?, low % power(extra)?);
        let kept = high * power(PRECISION - extra)? + low / unit;
        let up = match rest.cmp(&(unit - rest)) {
            Ordering::Less => false,
            Ordering::Equal => kept % 2 == 1,
            Ordering::Greater => true,
        };
        Self { negative: self.negative != other.negative, digits: kept + u128::from(up), scale }.fit()
    }

    pub fn plus(self, other: Self) -> Result<Self, Stop> {
        let scale = self.scale.max(other.scale);
        let (a, b) = (self.at_scale(scale)?, other.at_scale(scale)?);
        let sum = if self.negative == other.negative {
            Self { negative: self.negative, digits: a.checked_add(b).ok_or(TOO_LONG)?, scale }
        } else {
            let larger = if a >= b { self } else { other };
            Self { negative: larger.negative && a != b, digits: a.abs_diff(b), scale }
        };
        sum.fit()
    }

    pub fn minus(self, other: Self) -> Result<Self, Stop> {
        self.plus(Self { negative: !other.negative, ..other })
    }

    /// The quotient with as many decimals as Python gives it. The divisor is not zero.
    pub fn over(self, divisor: Self) -> Result<Self, Stop> {
        if divisor.is_zero() || divisor.digits >= LIMIT || self.scale < divisor.scale && self.digits >= LIMIT {
            return Err(TOO_LONG);
        }
        let negative = self.negative != divisor.negative;
        let ideal = self.scale.saturating_sub(divisor.scale);
        // Whole digits first, then one decimal after the other, as on paper.
        let raise = power(divisor.scale.saturating_sub(self.scale))?;
        let top = self.digits.checked_mul(raise).ok_or(TOO_LONG)?;
        let (mut digits, mut rest) = (top / divisor.digits, top % divisor.digits);
        let mut scale = ideal;
        while rest != 0 && digits < LIMIT * 10 {
            rest *= 10;
            digits = digits * 10 + rest / divisor.digits;
            rest %= divisor.digits;
            scale += 1;
        }
        if rest != 0 && digits % 5 == 0 {
            // More follows, so this is no exact half and no exact ten.
            digits += 1;
        }
        Self { negative, digits, scale }.fit()
    }

    pub fn compare(self, other: Self) -> Result<Ordering, Stop> {
        let difference = self.minus(other)?;
        Ok(if difference.is_zero() {
            Ordering::Equal
        } else if difference.negative {
            Ordering::Less
        } else {
            Ordering::Greater
        })
    }

    fn quantize(self, places: u32, half_up: bool) -> Result<Self, Stop> {
        let value = if self.scale > places {
            self.drop(self.scale - places, half_up)
        } else {
            Self { digits: self.at_scale(places)?, scale: places, ..self }
        };
        if value.digits < LIMIT { Ok(value) } else { Err(TOO_LONG) }
    }

    /// `quantize(..., ROUND_HALF_UP)`.
    pub fn round(self, places: u32) -> Result<Self, Stop> {
        self.quantize(places, true)
    }

    /// `quantize(..., ROUND_HALF_EVEN)`.
    pub fn round_even(self, places: u32) -> Result<Self, Stop> {
        self.quantize(places, false)
    }

    /// `quantize(..., ROUND_DOWN)`.
    pub fn round_down(self, places: u32) -> Result<Self, Stop> {
        if self.scale <= places {
            return self.quantize(places, false);
        }
        let unit = power(self.scale - places)?;
        Ok(Self { digits: self.digits / unit, scale: places, ..self })
    }

    /// `float(value)`.
    pub fn float(self) -> Result<f64, Stop> {
        Plain(self).to_string().parse().map_err(|_| TOO_LONG)
    }
}

/// The text of `format(value, "f")`: never an exponent.
#[derive(Debug, Clone, Copy)]
pub struct Plain(pub Num);

impl fmt::Display for Plain {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let scale = self.0.scale as usize;
        let digits = format!("{:0>width$}", self.0.digits, width = scale + 1);
        let (whole, fraction) = digits.split_at(digits.len() - scale);
        let sign = if self.0.negative { "-" } else { "" };
        let point = if scale == 0 { "" } else { "." };
        write!(f, "{sign}{whole}{point}{fraction}")
    }
}

impl Serialize for Plain {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_str(self)
    }
}

/// The text of `str(value)`, which turns to an exponent for very small numbers.
impl fmt::Display for Num {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let digits = self.digits.to_string();
        let scale = self.scale as usize;
        if scale < digits.len() + 6 {
            return Plain(*self).fmt(f);
        }
        let (first, rest) = digits.split_at(1);
        let sign = if self.negative { "-" } else { "" };
        let point = if rest.is_empty() { "" } else { "." };
        write!(f, "{sign}{first}{point}{rest}E-{}", scale + 1 - digits.len())
    }
}

impl Serialize for Num {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_str(self)
    }
}

/// A `NUMERIC` column selected as `column::text`. For the way back bind the text: `$1::text::numeric`.
impl Type<Postgres> for Num {
    fn type_info() -> PgTypeInfo {
        <str as Type<Postgres>>::type_info()
    }

    fn compatible(ty: &PgTypeInfo) -> bool {
        <str as Type<Postgres>>::compatible(ty)
    }
}

impl<'r> Decode<'r, Postgres> for Num {
    fn decode(value: PgValueRef<'r>) -> Result<Self, BoxDynError> {
        let text = <&str as Decode<Postgres>>::decode(value)?;
        Self::read(text).ok().flatten().ok_or_else(|| "a number of another form".into())
    }
}

/// `float(text)` for a finite number, `None` for anything else Python refuses or cannot keep.
pub fn float_of(text: &str) -> Result<Option<f64>, Stop> {
    let text = py_strip(text);
    if parts(text).is_none() {
        return not_plain(text);
    }
    Ok(text.parse().ok().filter(|value: &f64| value.is_finite()))
}

/// A float that both sides certainly write alike.
pub fn sure(value: f64) -> Result<f64, Stop> {
    if plain(value) { Ok(value) } else { Err(Stop::Forward("a fraction that Python may write in another form")) }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    #[test]
    fn reads_what_python_reads() {
        for (text, shown, plain) in [
            ("12.340", "12.340", "12.340"),
            (" -0.00 ", "-0.00", "-0.00"),
            ("007", "7", "7"),
            ("+.5", "0.5", "0.5"),
            ("5.", "5", "5"),
            ("1.5E+1", "15", "15"),
            ("1e-7", "1E-7", "0.0000001"),
            ("12e-9", "1.2E-8", "0.000000012"),
            ("0.000001", "0.000001", "0.000001"),
            ("0E-7", "0E-7", "0.0000000"),
        ] {
            assert_eq!(num(text).to_string(), shown, "{text}");
            assert_eq!(Plain(num(text)).to_string(), plain, "{text}");
        }
        for text in ["", "  ", ".", "-", "1,5", "abc", "NaN", "inf", "1e", "1 2", "--1", "1.2.3", "0x10"] {
            assert!(Num::read(text).unwrap().is_none(), "{text}");
        }
        for text in ["1_000", "٣", "1E+2", "1e40", &"9".repeat(40)] {
            assert!(Num::read(text).is_err(), "{text}");
        }
    }

    #[test]
    fn calculates_like_python() {
        assert_eq!(num("1.50").times(num("2.0")).unwrap().to_string(), "3.000");
        assert_eq!(num("-0").times(num("5")).unwrap().to_string(), "-0");
        assert_eq!(num("1.5").plus(num("-1.50")).unwrap().to_string(), "0.00");
        assert_eq!(num("-0").plus(num("0")).unwrap().to_string(), "0");
        assert_eq!(num("0.1").minus(num("0.35")).unwrap().to_string(), "-0.25");
        let long = num("0.1234567890123456").times(num("12.34567890123456")).unwrap();
        assert_eq!(long.to_string(), "1.524157875323881726870921384");
        for (a, b, product) in [
            ("123456789012345.67", "1.234567890123456789012345678", "152415787532388.3565157751355"),
            ("-3000000.103000000000", "0.3333333333333333333333333333", "-1000000.034333333333333333333"),
            ("99999999999999.5", "1.000000000000000000000000005", "99999999999999.50000000000050"),
        ] {
            assert_eq!(num(a).times(num(b)).unwrap().to_string(), product, "{a} {b}");
        }
        assert!(num("9999999999999999999999999999").times(num("9999999999999999999999999999")).is_err());
        assert!(num("9999999999999999999999999999.6").plus(Num::ZERO).is_err());
        assert_eq!(
            num("9999999999999999999999999.9996").plus(Num::ZERO).unwrap().to_string(),
            "10000000000000000000000000.00"
        );
    }

    #[test]
    fn divides_like_python() {
        for (a, b, quotient) in [
            ("10", "4", "2.5"),
            ("10.00", "2", "5.00"),
            ("1", "3", "0.3333333333333333333333333333"),
            ("2", "3", "0.6666666666666666666666666667"),
            ("-20", "3", "-6.666666666666666666666666667"),
            ("1", "0.5", "2"),
            ("0", "7", "0"),
            ("0.001", "8", "0.000125"),
            ("100", "7", "14.28571428571428571428571429"),
        ] {
            assert_eq!(num(a).over(num(b)).unwrap().to_string(), quotient, "{a} / {b}");
        }
        assert!(Num::ONE.over(Num::ZERO).is_err());
    }

    #[test]
    fn rounds_like_python() {
        for (text, places, up, even) in [
            ("2.5", 0, "3", "2"),
            ("0.125", 2, "0.13", "0.12"),
            ("0.135", 2, "0.14", "0.14"),
            ("-0.005", 2, "-0.01", "-0.00"),
            ("-0.004", 2, "-0.00", "-0.00"),
            ("1", 3, "1.000", "1.000"),
            ("0.0049999", 2, "0.00", "0.00"),
        ] {
            assert_eq!(num(text).round(places).unwrap().to_string(), up, "{text}");
            assert_eq!(num(text).round_even(places).unwrap().to_string(), even, "{text}");
        }
        assert!(num("9999999999999999999999999999").round(2).is_err());
    }

    #[test]
    fn compares_and_converts() {
        assert_eq!(num("1.0").compare(num("1")).unwrap(), Ordering::Equal);
        assert_eq!(num("-2").compare(num("1")).unwrap(), Ordering::Less);
        assert_eq!(num("0.02").compare(num("0.01")).unwrap(), Ordering::Greater);
        assert_eq!(Num::of_float(20500.0).unwrap().to_string(), "20500.0");
        assert_eq!(Num::of_float(1e-5).unwrap().to_string(), "0.00001");
        assert!(Num::of_float(1e16).is_err() && Num::of_float(f64::NAN).is_err());
        assert_eq!(num("20500.10").float().unwrap(), 20500.1);
    }

    #[test]
    fn floats() {
        assert_eq!(float_of(" 1.5e3 ").unwrap(), Some(1500.0));
        for text in ["", "high", "nan", "1e999"] {
            assert_eq!(float_of(text).unwrap(), None, "{text}");
        }
        assert!(float_of("1_0").is_err());
        assert!(sure(0.0).is_ok() && sure(-1.5).is_ok() && sure(1e-4).is_ok());
        assert!(sure(-0.0).is_err() && sure(9e-5).is_err() && sure(1e16).is_err());
    }
}
