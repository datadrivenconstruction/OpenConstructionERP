//! The package plan and the owner-furnished items of the delivery model, read only: what the route of
//! an item is checked against (`delivery_model.plant_port` and rule 10). The delivery model ships
//! with the platform, so the register never answers as if it were missing.

use std::collections::BTreeMap;

use oe_core::{Stop, stored::failed};
use sqlx::PgConnection;

const OWNER_FURNISHED: [&str; 2] = ["owner_furnished_contractor_installed", "owner_furnished_owner_installed"];

#[derive(sqlx::FromRow)]
struct Package {
    id: String,
    builds: bool,
    supplies: bool,
    top: bool,
}

#[derive(sqlx::FromRow)]
pub struct Furnished {
    id: String,
    install_by: String,
    package_id: Option<String>,
    status: String,
}

impl Furnished {
    fn installer(&self) -> Option<&str> {
        self.package_id.as_deref().filter(|_| self.install_by == "package")
    }

    /// How far the item got, in the words of an item of the register.
    pub fn progress(&self) -> Option<&'static str> {
        match self.status.as_str() {
            "ordered" => Some("ordered"),
            "delivered" | "handed_to_installer" => Some("delivered"),
            _ => None,
        }
    }
}

pub struct Plan {
    /// `None` while the project has no delivery model.
    packages: Option<Vec<Package>>,
    furnished: BTreeMap<String, Furnished>,
}

impl Plan {
    pub async fn load(db: &mut PgConnection, project: &str) -> Result<Self, Stop> {
        let model: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_delivery_model_model WHERE project_id = $1)")
                .bind(project)
                .fetch_one(&mut *db)
                .await?;
        let mut packages = None;
        if model {
            let sql = "SELECT id, builds, (supplies OR builds) AS supplies, parent_id IS NULL AS top \
                         FROM oe_delivery_model_package WHERE project_id = $1 AND status <> 'cancelled'";
            packages = Some(sqlx::query_as(sql).bind(project).fetch_all(&mut *db).await.map_err(failed)?);
        }
        let sql = "SELECT id, install_by, package_id, status FROM oe_delivery_model_ofi WHERE project_id = $1";
        let furnished: Vec<Furnished> = sqlx::query_as(sql).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
        let furnished = furnished.into_iter().map(|item| (item.id.clone(), item)).collect();
        Ok(Self { packages, furnished })
    }

    pub fn exists(&self) -> bool {
        self.packages.is_some()
    }

    pub fn furnished(&self, id: &str) -> Option<&Furnished> {
        self.furnished.get(id)
    }

    /// What is wrong with the route of an item, as `calc.route_errors` words it.
    pub fn route_errors(&self, route: Option<&str>, package: Option<&str>, furnished: Option<&str>) -> Vec<String> {
        let one = |code: &str| vec![code.to_owned()];
        let because = |reason: &str| vec![format!("route_inconsistent_with_package_plan:{reason}")];
        let Some(route) = route else { return one("route_missing") };
        let Some(packages) = &self.packages else { return one("package_plan_unavailable") };
        let found = package.and_then(|id| packages.iter().find(|row| row.id == id));
        if package.is_some() && found.is_none() {
            return because("package_not_in_plan");
        }
        if route == "contractor_furnished_installed" {
            let Some(found) = found else { return because("package_required") };
            if !found.supplies {
                return because("package_does_not_supply");
            }
            let mut builders = packages.iter().filter(|row| row.builds && row.top);
            return match (builders.next(), builders.next()) {
                (Some(only), None) if only.id != found.id => because("single_package_form"),
                _ => Vec::new(),
            };
        }
        let Some(furnished) = furnished.and_then(|id| self.furnished(id)) else {
            return because("owner_furnished_item_required");
        };
        if OWNER_FURNISHED.contains(&route) {
            if route == "owner_furnished_owner_installed" {
                return if furnished.installer().is_some() { because("owner_installs") } else { Vec::new() };
            }
            let Some(found) = found else { return because("package_required") };
            let matches = furnished.installer() == Some(found.id.as_str());
            return if matches { Vec::new() } else { because("installer_mismatch") };
        }
        if route == "owner_procured_novated" {
            return if found.is_some() { Vec::new() } else { because("package_required") };
        }
        one("unknown_route")
    }
}
