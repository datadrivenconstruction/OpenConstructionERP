"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_connectors_source": [
   {
    "project_id": "{shared}",
    "kind": "watched_folder",
    "name": "",
    "root_path": "",
    "enabled": true,
    "last_synced_at": "0ü last_synced_at shared",
    "last_result": "{}",
    "created_by": "0ü created_by shared",
    "metadata": "{}",
    "id": "bde0ba36-c59c-5d48-8a60-4b4f614b1a21",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "kind": "watched_folder",
    "name": "",
    "root_path": "",
    "enabled": false,
    "last_synced_at": null,
    "last_result": null,
    "created_by": null,
    "metadata": "{}",
    "id": "cf75a53f-6144-596f-82af-39e0cb22041c",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "kind": "watched_folder",
    "name": "",
    "root_path": "",
    "enabled": true,
    "last_synced_at": "",
    "last_result": "{}",
    "created_by": "",
    "metadata": "{}",
    "id": "c2244222-05da-510b-b84d-523a9fe1982c",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "kind": "3ü kind shared",
    "name": "3ü name shared",
    "root_path": "3ü root_path shared",
    "enabled": false,
    "last_synced_at": "3ü last_synced_at shared",
    "last_result": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "c95ee21e-2487-595e-8fe4-d6be941ad64e",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "kind": "4ü kind shared",
    "name": "4ü name shared",
    "root_path": "4ü root_path shared",
    "enabled": true,
    "last_synced_at": "4ü last_synced_at shared",
    "last_result": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "1fb3cb6b-d509-5749-8dee-a8cd3e38bd54",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "kind": "watched_folder",
    "name": "",
    "root_path": "",
    "enabled": true,
    "last_synced_at": "0ü last_synced_at own",
    "last_result": "{}",
    "created_by": "0ü created_by own",
    "metadata": "{}",
    "id": "f0fbfc8e-7433-59d7-b6c9-7e81c59cae2e",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "kind": "watched_folder",
    "name": "",
    "root_path": "",
    "enabled": false,
    "last_synced_at": null,
    "last_result": null,
    "created_by": null,
    "metadata": "{}",
    "id": "258d377b-3896-5df3-a380-ea31d5bf4f83",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "kind": "watched_folder",
    "name": "",
    "root_path": "",
    "enabled": true,
    "last_synced_at": "",
    "last_result": "{}",
    "created_by": "",
    "metadata": "{}",
    "id": "4aff96c3-99e4-5aea-9561-22bb5442df7e",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "kind": "3ü kind own",
    "name": "3ü name own",
    "root_path": "3ü root_path own",
    "enabled": false,
    "last_synced_at": "3ü last_synced_at own",
    "last_result": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by own",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "73e69f4b-428b-5672-87a4-aabdf3020b0f",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "kind": "4ü kind own",
    "name": "4ü name own",
    "root_path": "4ü root_path own",
    "enabled": true,
    "last_synced_at": "4ü last_synced_at own",
    "last_result": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by own",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "2a6e27f5-5e37-5cd0-add4-6a00d50f5ce8",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "kind": "watched_folder",
    "name": "",
    "root_path": "",
    "enabled": true,
    "last_synced_at": "0ü last_synced_at foreign",
    "last_result": "{}",
    "created_by": "0ü created_by foreign",
    "metadata": "{}",
    "id": "4d58b336-af92-579a-885d-a73869def5b4",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "kind": "watched_folder",
    "name": "",
    "root_path": "",
    "enabled": false,
    "last_synced_at": null,
    "last_result": null,
    "created_by": null,
    "metadata": "{}",
    "id": "8767a4cc-f756-5cca-9af2-c0ed3f56f44b",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "kind": "watched_folder",
    "name": "",
    "root_path": "",
    "enabled": true,
    "last_synced_at": "",
    "last_result": "{}",
    "created_by": "",
    "metadata": "{}",
    "id": "9b3f0ac2-ce57-5505-8253-ab1fba7725e3",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "kind": "3ü kind foreign",
    "name": "3ü name foreign",
    "root_path": "3ü root_path foreign",
    "enabled": false,
    "last_synced_at": "3ü last_synced_at foreign",
    "last_result": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by foreign",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "63367b6c-b7b7-54d8-9d0f-4c6b86df8144",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "kind": "4ü kind foreign",
    "name": "4ü name foreign",
    "root_path": "4ü root_path foreign",
    "enabled": true,
    "last_synced_at": "4ü last_synced_at foreign",
    "last_result": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by foreign",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "0627b5c4-e5e5-574d-b1c8-6f0c4defdd4d",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "kind": "watched_folder",
    "name": "",
    "root_path": "",
    "enabled": true,
    "last_synced_at": "0ü last_synced_at archived",
    "last_result": "{}",
    "created_by": "0ü created_by archived",
    "metadata": "{}",
    "id": "af057e63-1c00-507d-9d6f-6d0135f1e0d8",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "kind": "watched_folder",
    "name": "",
    "root_path": "",
    "enabled": false,
    "last_synced_at": null,
    "last_result": null,
    "created_by": null,
    "metadata": "{}",
    "id": "49765341-3d6e-514f-8c78-0698e14a2933",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "kind": "watched_folder",
    "name": "",
    "root_path": "",
    "enabled": true,
    "last_synced_at": "",
    "last_result": "{}",
    "created_by": "",
    "metadata": "{}",
    "id": "50a36459-6752-5726-8b54-3dfe9d74a986",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "kind": "3ü kind archived",
    "name": "3ü name archived",
    "root_path": "3ü root_path archived",
    "enabled": false,
    "last_synced_at": "3ü last_synced_at archived",
    "last_result": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by archived",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "7c918d85-566f-5e2f-b69e-b8368b48357a",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "kind": "4ü kind archived",
    "name": "4ü name archived",
    "root_path": "4ü root_path archived",
    "enabled": true,
    "last_synced_at": "4ü last_synced_at archived",
    "last_result": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by archived",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "60af0758-2cab-5b59-96b2-69bcf6077917",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ]
 },
 "cases": [
  {
   "name": "list_sources: all rows",
   "path": "/api/v1/connectors/sources/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_sources: an unknown parameter",
   "path": "/api/v1/connectors/sources/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_source: row 0",
   "path": "/api/v1/connectors/sources/bde0ba36-c59c-5d48-8a60-4b4f614b1a21",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_source: row 1",
   "path": "/api/v1/connectors/sources/cf75a53f-6144-596f-82af-39e0cb22041c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_source: row 2",
   "path": "/api/v1/connectors/sources/c2244222-05da-510b-b84d-523a9fe1982c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_source: row 3",
   "path": "/api/v1/connectors/sources/c95ee21e-2487-595e-8fe4-d6be941ad64e",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_source: row 4",
   "path": "/api/v1/connectors/sources/1fb3cb6b-d509-5749-8dee-a8cd3e38bd54",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_source: a row of a foreign project",
   "path": "/api/v1/connectors/sources/f0fbfc8e-7433-59d7-b6c9-7e81c59cae2e",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_source: an unknown id",
   "path": "/api/v1/connectors/sources/82a4240b-d4b1-56b2-8f94-ad20cf3b7373",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_source: no id",
   "path": "/api/v1/connectors/sources/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_source: an unknown parameter",
   "path": "/api/v1/connectors/sources/bde0ba36-c59c-5d48-8a60-4b4f614b1a21?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
