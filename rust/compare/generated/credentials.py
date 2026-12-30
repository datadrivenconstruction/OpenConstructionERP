"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_credentials_requirement": [
   {
    "project_id": "{shared}",
    "credential_type": "0ü credential_type shared",
    "applies_to": "all",
    "holder_kind": "person",
    "is_blocking": true,
    "grace_days": 7,
    "description": "",
    "is_active": true,
    "metadata": "{}",
    "created_by": "0ü created_by shared",
    "id": "752df199-dbc5-587c-ab44-617fcc4700f3",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "credential_type": "1ü credential_type shared",
    "applies_to": "all",
    "holder_kind": "person",
    "is_blocking": false,
    "grace_days": 0,
    "description": "",
    "is_active": false,
    "metadata": "{}",
    "created_by": null,
    "id": "dc6b64d5-f59a-5ef6-aea8-b323f56156ca",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "credential_type": "2ü credential_type shared",
    "applies_to": "all",
    "holder_kind": "person",
    "is_blocking": true,
    "grace_days": 0,
    "description": "",
    "is_active": true,
    "metadata": "{}",
    "created_by": "",
    "id": "07d55759-0743-56a2-b8e1-2422264d2c39",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "credential_type": "3ü credential_type shared",
    "applies_to": "3ü applies_to shared",
    "holder_kind": "3ü holder_kind s",
    "is_blocking": false,
    "grace_days": 2147483647,
    "description": "3ü description shared",
    "is_active": false,
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by shared",
    "id": "0947ec40-a269-52eb-8b55-f3f08c763972",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "credential_type": "4ü credential_type shared",
    "applies_to": "4ü applies_to shared",
    "holder_kind": "4ü holder_kind s",
    "is_blocking": true,
    "grace_days": -3,
    "description": "4ü description shared",
    "is_active": true,
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by shared",
    "id": "29ad135f-b898-5bbe-bd94-b19aac458048",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "credential_type": "0ü credential_type own",
    "applies_to": "all",
    "holder_kind": "person",
    "is_blocking": true,
    "grace_days": 7,
    "description": "",
    "is_active": true,
    "metadata": "{}",
    "created_by": "0ü created_by own",
    "id": "b50021d9-91cc-53a4-af0a-e26f76fcbe3b",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "credential_type": "1ü credential_type own",
    "applies_to": "all",
    "holder_kind": "person",
    "is_blocking": false,
    "grace_days": 0,
    "description": "",
    "is_active": false,
    "metadata": "{}",
    "created_by": null,
    "id": "a7f79cc6-69b3-5463-9ed6-9e8e00209d78",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "credential_type": "2ü credential_type own",
    "applies_to": "all",
    "holder_kind": "person",
    "is_blocking": true,
    "grace_days": 0,
    "description": "",
    "is_active": true,
    "metadata": "{}",
    "created_by": "",
    "id": "8fb1f492-0c75-5c58-ac49-80c7a61876a0",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "credential_type": "3ü credential_type own",
    "applies_to": "3ü applies_to own",
    "holder_kind": "3ü holder_kind o",
    "is_blocking": false,
    "grace_days": 2147483647,
    "description": "3ü description own",
    "is_active": false,
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by own",
    "id": "f8b538d2-7ec1-5f5f-800b-24a01247350f",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "credential_type": "4ü credential_type own",
    "applies_to": "4ü applies_to own",
    "holder_kind": "4ü holder_kind o",
    "is_blocking": true,
    "grace_days": -3,
    "description": "4ü description own",
    "is_active": true,
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by own",
    "id": "97205136-d0b0-5dbb-b4d2-57ca47cabfcb",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "credential_type": "0ü credential_type foreign",
    "applies_to": "all",
    "holder_kind": "person",
    "is_blocking": true,
    "grace_days": 7,
    "description": "",
    "is_active": true,
    "metadata": "{}",
    "created_by": "0ü created_by foreign",
    "id": "7fc61771-9186-5569-9d0f-3c6d43898624",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "credential_type": "1ü credential_type foreign",
    "applies_to": "all",
    "holder_kind": "person",
    "is_blocking": false,
    "grace_days": 0,
    "description": "",
    "is_active": false,
    "metadata": "{}",
    "created_by": null,
    "id": "2fb0d4c5-db25-5b30-b80b-bc2f850fd34f",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "credential_type": "2ü credential_type foreign",
    "applies_to": "all",
    "holder_kind": "person",
    "is_blocking": true,
    "grace_days": 0,
    "description": "",
    "is_active": true,
    "metadata": "{}",
    "created_by": "",
    "id": "0eb68bc1-dd13-5acd-b159-2b7b824d5479",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "credential_type": "3ü credential_type foreign",
    "applies_to": "3ü applies_to foreign",
    "holder_kind": "3ü holder_kind f",
    "is_blocking": false,
    "grace_days": 2147483647,
    "description": "3ü description foreign",
    "is_active": false,
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by foreign",
    "id": "975d6391-5364-50af-9d0a-5c64ff593aa0",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "credential_type": "4ü credential_type foreign",
    "applies_to": "4ü applies_to foreign",
    "holder_kind": "4ü holder_kind f",
    "is_blocking": true,
    "grace_days": -3,
    "description": "4ü description foreign",
    "is_active": true,
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by foreign",
    "id": "6c3f2c52-37f7-56ad-b797-75bee20832e5",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "credential_type": "0ü credential_type archived",
    "applies_to": "all",
    "holder_kind": "person",
    "is_blocking": true,
    "grace_days": 7,
    "description": "",
    "is_active": true,
    "metadata": "{}",
    "created_by": "0ü created_by archived",
    "id": "b7c6b649-fbfb-559c-96cb-3ce08599f52b",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "credential_type": "1ü credential_type archived",
    "applies_to": "all",
    "holder_kind": "person",
    "is_blocking": false,
    "grace_days": 0,
    "description": "",
    "is_active": false,
    "metadata": "{}",
    "created_by": null,
    "id": "8a89cd38-ddf8-5daa-8bd6-b4de8cfdcc7f",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "credential_type": "2ü credential_type archived",
    "applies_to": "all",
    "holder_kind": "person",
    "is_blocking": true,
    "grace_days": 0,
    "description": "",
    "is_active": true,
    "metadata": "{}",
    "created_by": "",
    "id": "dbb4a9af-0d26-513a-8bf9-d8ca80bc9c17",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "credential_type": "3ü credential_type archived",
    "applies_to": "3ü applies_to archived",
    "holder_kind": "3ü holder_kind a",
    "is_blocking": false,
    "grace_days": 2147483647,
    "description": "3ü description archived",
    "is_active": false,
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by archived",
    "id": "46b4f086-a403-53e6-9e10-a284446c5c52",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "credential_type": "4ü credential_type archived",
    "applies_to": "4ü applies_to archived",
    "holder_kind": "4ü holder_kind a",
    "is_blocking": true,
    "grace_days": -3,
    "description": "4ü description archived",
    "is_active": true,
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by archived",
    "id": "60370613-6d9d-56a5-96ba-c74ae61ad68d",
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
   "name": "list_requirements: all rows",
   "path": "/api/v1/credentials/requirements/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_requirements: include_inactive on",
   "path": "/api/v1/credentials/requirements/?project_id={shared}&include_inactive=true",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_requirements: include_inactive off",
   "path": "/api/v1/credentials/requirements/?project_id={shared}&include_inactive=false",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_requirements: bad include_inactive='nothing'",
   "path": "/api/v1/credentials/requirements/?project_id={shared}&include_inactive=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_requirements: bad include_inactive=''",
   "path": "/api/v1/credentials/requirements/?project_id={shared}&include_inactive=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_requirements: an unknown parameter",
   "path": "/api/v1/credentials/requirements/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
