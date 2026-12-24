// Why a bundle import was refused; overlays the shared locale bundle.
export default {
  translation: {
    "api_errors.bundle.replace_loses_rows": "Nothing was changed. Replacing would permanently delete data this archive cannot restore: {{kinds}}. Import the archive as a new project instead.",
    "api_errors.bundle.replace_sealed_tender": "Nothing was changed. The project has sealed tender packages that are not opened yet ({{kinds}}), and an archive never carries their bids. Open them first or import the archive as a new project.",
    "api_errors.bundle.replace_damaged_metadata": "Nothing was changed. This archive was made by an earlier version that did not store part of the data ({{kinds}}), and replacing would erase it. Import the archive as a new project instead.",
  },
};
