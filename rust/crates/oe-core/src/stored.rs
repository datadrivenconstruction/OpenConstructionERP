//! Columns whose stored form Python checks or changes before it answers. A value that is not
//! certain to come out of Python as it comes out of here fails to load, and Python answers.

use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{
    Decode, Postgres, Type,
    error::BoxDynError,
    postgres::{PgTypeInfo, PgValueRef},
};

use crate::{Stop, text::is_id};

pub type Record = Map<String, Value>;

/// A JSON column selected as `column::text`, with the shape the answer promises.
#[derive(Debug, Default, Clone, Serialize)]
#[serde(transparent)]
pub struct Stored<T>(pub T);

/// An id in the one spelling both sides write.
#[derive(Debug, Default, Clone, Serialize)]
#[serde(transparent)]
pub struct Id(pub String);

pub trait Shape: Sized {
    fn read(value: Value) -> Option<Self>;
}

impl<T: Shape> Stored<T> {
    /// What Python answers to a create that does not refresh the row: the value as it was stored, with its
    /// own order of fields. A row that is read again has the order of `jsonb`.
    pub fn sent(value: Value) -> Result<Self, Stop> {
        T::read(value).map(Self).ok_or(Stop::Forward("a stored value of another shape"))
    }
}

impl Shape for Record {
    fn read(value: Value) -> Option<Self> {
        match value {
            Value::Object(fields) => Some(fields),
            _ => None,
        }
    }
}

impl Shape for String {
    fn read(value: Value) -> Option<Self> {
        match value {
            Value::String(text) => Some(text),
            _ => None,
        }
    }
}

impl<T: Shape> Shape for Vec<T> {
    fn read(value: Value) -> Option<Self> {
        match value {
            Value::Array(items) => items.into_iter().map(T::read).collect(),
            _ => None,
        }
    }
}

/// Any value, for a column whose shape the answer leaves open.
impl Shape for Value {
    fn read(value: Value) -> Option<Self> {
        Some(value)
    }
}

/// A stored JSON `null` reads as nothing, like an empty column.
impl<T: Shape> Shape for Option<T> {
    fn read(value: Value) -> Option<Self> {
        if value.is_null() { Some(None) } else { T::read(value).map(Some) }
    }
}

/// A fraction from a column that Python itself keeps as `float`, never money.
#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
#[serde(transparent)]
pub struct Fraction(pub f64);

/// Whether both sides write the number alike. Python turns to an exponent below 0.0001 and from
/// 1e16 on, and whole numbers beyond 64 bits arrive here as such large fractions.
#[must_use]
pub fn plain(number: f64) -> bool {
    number == 0.0 && number.is_sign_positive() || (1e-4..1e16).contains(&number.abs())
}

/// The same for every number in a stored value.
#[must_use]
pub fn alike(value: &Value) -> bool {
    match value {
        Value::Number(number) => !number.is_f64() || number.as_f64().is_some_and(plain),
        Value::Array(items) => items.iter().all(alike),
        Value::Object(fields) => fields.values().all(alike),
        _ => true,
    }
}

#[must_use]
pub fn read<T: Shape>(text: &str) -> Option<T> {
    serde_json::from_str(text).ok().filter(alike).and_then(T::read)
}

impl<T> Type<Postgres> for Stored<T> {
    fn type_info() -> PgTypeInfo {
        <str as Type<Postgres>>::type_info()
    }

    fn compatible(ty: &PgTypeInfo) -> bool {
        <str as Type<Postgres>>::compatible(ty)
    }
}

impl<'r, T: Shape> Decode<'r, Postgres> for Stored<T> {
    fn decode(value: PgValueRef<'r>) -> Result<Self, BoxDynError> {
        let text = <&str as Decode<Postgres>>::decode(value)?;
        Ok(Self(read(text).ok_or("a stored value of another shape")?))
    }
}

impl Type<Postgres> for Id {
    fn type_info() -> PgTypeInfo {
        <str as Type<Postgres>>::type_info()
    }

    fn compatible(ty: &PgTypeInfo) -> bool {
        <str as Type<Postgres>>::compatible(ty)
    }
}

impl<'r> Decode<'r, Postgres> for Id {
    fn decode(value: PgValueRef<'r>) -> Result<Self, BoxDynError> {
        let text = <&str as Decode<Postgres>>::decode(value)?;
        if is_id(text) { Ok(Self(text.to_owned())) } else { Err("an id in another form".into()) }
    }
}

impl Type<Postgres> for Fraction {
    fn type_info() -> PgTypeInfo {
        <f64 as Type<Postgres>>::type_info()
    }
}

impl<'r> Decode<'r, Postgres> for Fraction {
    fn decode(value: PgValueRef<'r>) -> Result<Self, BoxDynError> {
        let number = <f64 as Decode<Postgres>>::decode(value)?;
        if plain(number) { Ok(Self(number)) } else { Err("a fraction Python writes with an exponent".into()) }
    }
}

/// Tell a value that is left to Python from a failed query.
#[must_use]
pub fn failed(error: sqlx::Error) -> Stop {
    match error {
        sqlx::Error::ColumnDecode { .. } => Stop::Forward("a stored value of another shape"),
        other => other.into(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn written<T: Shape + Serialize>(text: &str) -> Option<String> {
        read::<T>(text).map(|value| serde_json::to_string(&Stored(value)).unwrap())
    }

    #[test]
    fn records_come_out_as_they_were_stored() {
        for text in [
            r#"{"z":1,"a":{"y":null,"b":[true,"x"]}}"#,
            r#"{"lat":52.520006599999995,"lng":-0.0001,"n":-7}"#,
            r#"[0.0,1.0,0.30000000000000004,1234567890123.25,9999999999999998.0,18446744073709551615]"#,
        ] {
            let read = if text.starts_with('{') { written::<Record>(text) } else { written_list(text) };
            assert_eq!(read.as_deref(), Some(text));
        }
        assert_eq!(written::<Record>(r#"{"a": 1E5}"#).unwrap(), r#"{"a":100000.0}"#);
    }

    fn written_list(text: &str) -> Option<String> {
        let value: Value = serde_json::from_str(text).unwrap();
        alike(&value).then(|| value.to_string())
    }

    #[test]
    fn numbers_python_writes_differently() {
        for number in ["1e16", "0.00001", "-0.0", "-0", "1e-7", "99999999999999999999", "-1e300"] {
            assert!(read::<Record>(&format!(r#"{{"a":[{number}]}}"#)).is_none(), "{number}");
        }
    }

    #[test]
    fn shapes() {
        assert_eq!(written::<Vec<String>>(r#"["b", "ä"]"#).unwrap(), r#"["b","ä"]"#);
        assert_eq!(written::<Vec<Record>>(r#"[{"code": "USD"}]"#).unwrap(), r#"[{"code":"USD"}]"#);
        assert_eq!(written::<Option<Record>>("null").unwrap(), "null");
        assert!(read::<Record>("null").is_none());
        assert!(read::<Vec<String>>(r#"["a", 5]"#).is_none());
        assert!(read::<Vec<String>>(r#""a""#).is_none());
        assert!(read::<Option<Record>>("[]").is_none());
        assert!(read::<Record>("{").is_none());
    }
}
