//! What the PostgreSQL driver hands over. Runs where `DATABASE_URL` is set, which CI has to do.

use oe_core::{Money, Settings, config::Env};

#[tokio::test]
async fn amounts_keep_the_scale_they_are_stored_with() {
    let Ok(url) = std::env::var("DATABASE_URL") else {
        assert!(std::env::var_os("CI").is_none(), "DATABASE_URL is not set");
        return;
    };
    let pools = Settings::load(&Env::from_pairs(&[("DATABASE_URL", &url)])).unwrap().pools().unwrap();
    for (value, text) in [
        ("0::numeric(18,2)", "0.00"),
        ("0::numeric(18,4)", "0.0000"),
        ("0::numeric(18,7)", "0E-7"),
        ("0::numeric", "0"),
        ("12.5::numeric(18,4)", "12.5000"),
        ("-1234567.10::numeric", "-1234567.10"),
        ("100000::numeric", "100000"),
        ("0.0001::numeric", "0.0001"),
    ] {
        let query = sqlx::AssertSqlSafe(format!("SELECT {value}"));
        let read: Money = sqlx::query_scalar(query).fetch_one(&pools.work).await.unwrap();
        assert_eq!(read.to_string(), text, "{value}");
    }
    let slow = sqlx::query("SELECT pg_sleep(20)").execute(&pools.work).await;
    assert!(matches!(oe_core::Stop::from(slow.unwrap_err()), oe_core::Stop::Forward("database error")));
    let endless = sqlx::query_scalar::<_, Money>("SELECT 'NaN'::numeric").fetch_one(&pools.work).await;
    assert!(endless.is_err());
}
