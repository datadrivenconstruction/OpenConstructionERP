//! The connections a handler reads through.

use std::ops::Deref;

use futures_util::{future::BoxFuture, stream::BoxStream};
use sqlx::{
    Either, Error, Execute, Executor, PgPool, Postgres, SqlStr,
    error::BoxDynError,
    postgres::{PgArguments, PgQueryResult, PgRow, PgStatement, PgTypeInfo},
};

type Step = Either<PgQueryResult, PgRow>;

/// A pool that asks every query in the same few functions. Asked directly, the pool compiles its
/// whole protocol again for every module.
#[derive(Clone, Debug)]
pub struct Db(PgPool);

impl Db {
    #[must_use]
    pub const fn new(pool: PgPool) -> Self {
        Self(pool)
    }
}

impl Deref for Db {
    type Target = PgPool;

    fn deref(&self) -> &PgPool {
        &self.0
    }
}

/// A query without the types of its caller.
struct Asked {
    sql: SqlStr,
    arguments: Option<Result<Option<PgArguments>, BoxDynError>>,
    persistent: bool,
}

impl Asked {
    fn new<'q>(mut query: impl Execute<'q, Postgres>) -> Self {
        let arguments = Some(query.take_arguments());
        let persistent = query.persistent();
        Self { sql: query.sql(), arguments, persistent }
    }
}

impl Execute<'_, Postgres> for Asked {
    fn sql(self) -> SqlStr {
        self.sql
    }

    fn statement(&self) -> Option<&PgStatement> {
        None
    }

    fn take_arguments(&mut self) -> Result<Option<PgArguments>, BoxDynError> {
        self.arguments.take().unwrap_or(Ok(None))
    }

    fn persistent(&self) -> bool {
        self.persistent
    }
}

#[inline(never)]
fn steps(pool: &PgPool, asked: Asked) -> BoxStream<'static, Result<Step, Error>> {
    pool.fetch_many(asked)
}

#[inline(never)]
fn first(pool: &PgPool, asked: Asked) -> BoxFuture<'static, Result<Option<PgRow>, Error>> {
    pool.fetch_optional(asked)
}

impl<'c> Executor<'c> for &'_ Db {
    type Database = Postgres;

    fn fetch_many<'e, 'q: 'e, E>(self, query: E) -> BoxStream<'e, Result<Step, Error>>
    where
        'c: 'e,
        E: 'q + Execute<'q, Postgres>,
    {
        steps(&self.0, Asked::new(query))
    }

    fn fetch_optional<'e, 'q: 'e, E>(self, query: E) -> BoxFuture<'e, Result<Option<PgRow>, Error>>
    where
        'c: 'e,
        E: 'q + Execute<'q, Postgres>,
    {
        first(&self.0, Asked::new(query))
    }

    fn prepare_with<'e>(self, sql: SqlStr, parameters: &'e [PgTypeInfo]) -> BoxFuture<'e, Result<PgStatement, Error>>
    where
        'c: 'e,
    {
        self.0.prepare_with(sql, parameters)
    }
}
