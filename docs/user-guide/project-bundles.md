# Export and import a project

A project bundle (`.ocep`) carries a project to another installation or keeps a copy of it.

## Export

Open **Project Files**, press **Export**, choose a scope (**Metadata only**, **Documents**, **BIM models**, **DWG drawings** or **Full project**), press **Preview** and then **Download bundle**. You need to own the project or be an administrator.

## Import

Press **Import**, choose the file and pick a mode:

- **Create a new project**: the safest. Nothing existing changes.
- **Merge into existing project**: adds rows, skips those already there.
- **Replace existing project**: deletes the chosen project's rows that the bundle manages, then imports. This cannot be undone.

Merge and replace need ownership of the target project (or the Admin role). Creating a new project needs the Editor role or higher.

## Administrator note: export again after upgrading to 21.1.0

Bundles made by earlier versions **do not contain BOQ positions, markups, schedule activities or metadata**, although the export reported success. Backups made by earlier versions lack metadata as well.

After upgrading:

1. Export every project you keep as a bundle again.
2. Take a new backup.
3. Keep the old files only as a last resort.

Importing an old bundle warns about what is missing. **Replace existing project** is refused when it would delete positions, markups or activities that the old bundle cannot restore. Import it as a new project instead.
