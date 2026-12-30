"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_authority_submission_profile": [
   {
    "name": "0ü name shared",
    "jurisdiction": "0ü jurisdiction shared",
    "format_key": "generic_xml",
    "schema_version": "1.0",
    "root_element": "Document",
    "field_spec": "[]",
    "description": "",
    "is_builtin": true,
    "created_by": "0ü created_by shared",
    "id": "1e882b9f-2154-555d-9615-c5d6c4a08d4f",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "name": "1ü name shared",
    "jurisdiction": null,
    "format_key": "generic_xml",
    "schema_version": "1.0",
    "root_element": "Document",
    "field_spec": "[]",
    "description": "",
    "is_builtin": false,
    "created_by": null,
    "id": "d7b245fa-e57b-5ba2-a72e-527cb8dff3bb",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "name": "2ü name shared",
    "jurisdiction": "",
    "format_key": "generic_xml",
    "schema_version": "1.0",
    "root_element": "Document",
    "field_spec": "[]",
    "description": "",
    "is_builtin": true,
    "created_by": "",
    "id": "c6bada47-0722-598f-8fd7-ddbead169184",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "name": "3ü name shared",
    "jurisdiction": "3ü jurisdiction shared",
    "format_key": "3ü format_key shared",
    "schema_version": "3ü schema_version shared",
    "root_element": "3ü root_element shared",
    "field_spec": "[]",
    "description": "3ü description shared",
    "is_builtin": false,
    "created_by": "3ü created_by shared",
    "id": "7ae95f83-6054-527d-b62e-35b5f3e06ac6",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "name": "4ü name shared",
    "jurisdiction": "4ü jurisdiction shared",
    "format_key": "4ü format_key shared",
    "schema_version": "4ü schema_version shared",
    "root_element": "4ü root_element shared",
    "field_spec": "[]",
    "description": "4ü description shared",
    "is_builtin": true,
    "created_by": "4ü created_by shared",
    "id": "89a4ee91-f263-5150-9b77-5d63fe84c70b",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_authority_submission_submission": [
   {
    "project_id": "{shared}",
    "profile_id": "1e882b9f-2154-555d-9615-c5d6c4a08d4f",
    "title": "0ü title shared",
    "payload": "{}",
    "status": "draft",
    "generated_xml": "0ü generated_xml shared",
    "validation_report": "{}",
    "submitted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "metadata": "{}",
    "created_by": "0ü created_by shared",
    "id": "0f0a6912-fbbb-5284-b556-8ecdf2ab8385",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "profile_id": "d7b245fa-e57b-5ba2-a72e-527cb8dff3bb",
    "title": "1ü title shared",
    "payload": "{}",
    "status": "draft",
    "generated_xml": null,
    "validation_report": null,
    "submitted_at": null,
    "metadata": "{}",
    "created_by": null,
    "id": "ac90bfe3-78d5-5f7f-9421-bd376a2fc2b6",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "profile_id": "c6bada47-0722-598f-8fd7-ddbead169184",
    "title": "2ü title shared",
    "payload": "{}",
    "status": "draft",
    "generated_xml": "",
    "validation_report": "{}",
    "submitted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "metadata": "{}",
    "created_by": "",
    "id": "d70567aa-106a-5575-b9ee-ce917378414a",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "profile_id": "7ae95f83-6054-527d-b62e-35b5f3e06ac6",
    "title": "3ü title shared",
    "payload": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "status": "3ü status shared",
    "generated_xml": "3ü generated_xml shared",
    "validation_report": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "submitted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by shared",
    "id": "1ab57666-1a6c-58a7-9960-84a380036f57",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "profile_id": "89a4ee91-f263-5150-9b77-5d63fe84c70b",
    "title": "4ü title shared",
    "payload": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "status": "4ü status shared",
    "generated_xml": "4ü generated_xml shared",
    "validation_report": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "submitted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by shared",
    "id": "3c12ff89-7475-5e65-9b09-32f94a5418f9",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "profile_id": "1e882b9f-2154-555d-9615-c5d6c4a08d4f",
    "title": "0ü title own",
    "payload": "{}",
    "status": "draft",
    "generated_xml": "0ü generated_xml own",
    "validation_report": "{}",
    "submitted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "metadata": "{}",
    "created_by": "0ü created_by own",
    "id": "fc096e58-c530-55f7-9ace-bd39f952af0b",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "profile_id": "d7b245fa-e57b-5ba2-a72e-527cb8dff3bb",
    "title": "1ü title own",
    "payload": "{}",
    "status": "draft",
    "generated_xml": null,
    "validation_report": null,
    "submitted_at": null,
    "metadata": "{}",
    "created_by": null,
    "id": "bf4ea393-ab1c-540b-8845-742a96d5b19c",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "profile_id": "c6bada47-0722-598f-8fd7-ddbead169184",
    "title": "2ü title own",
    "payload": "{}",
    "status": "draft",
    "generated_xml": "",
    "validation_report": "{}",
    "submitted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "metadata": "{}",
    "created_by": "",
    "id": "cd4fff30-b04f-5f0e-8be6-d5c2681eece8",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "profile_id": "7ae95f83-6054-527d-b62e-35b5f3e06ac6",
    "title": "3ü title own",
    "payload": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "status": "3ü status own",
    "generated_xml": "3ü generated_xml own",
    "validation_report": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "submitted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by own",
    "id": "5d9908a6-e1df-5524-a619-508fe799419a",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "profile_id": "89a4ee91-f263-5150-9b77-5d63fe84c70b",
    "title": "4ü title own",
    "payload": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "status": "4ü status own",
    "generated_xml": "4ü generated_xml own",
    "validation_report": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "submitted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by own",
    "id": "47fd9278-1268-5156-b545-5c3b6158332f",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "profile_id": "1e882b9f-2154-555d-9615-c5d6c4a08d4f",
    "title": "0ü title foreign",
    "payload": "{}",
    "status": "draft",
    "generated_xml": "0ü generated_xml foreign",
    "validation_report": "{}",
    "submitted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "metadata": "{}",
    "created_by": "0ü created_by foreign",
    "id": "f446c0a2-c8f0-5a8b-87d0-0f36c1d49e9e",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "profile_id": "d7b245fa-e57b-5ba2-a72e-527cb8dff3bb",
    "title": "1ü title foreign",
    "payload": "{}",
    "status": "draft",
    "generated_xml": null,
    "validation_report": null,
    "submitted_at": null,
    "metadata": "{}",
    "created_by": null,
    "id": "93e28f6e-e4b8-5806-9fde-cb5dbb0c1fd0",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "profile_id": "c6bada47-0722-598f-8fd7-ddbead169184",
    "title": "2ü title foreign",
    "payload": "{}",
    "status": "draft",
    "generated_xml": "",
    "validation_report": "{}",
    "submitted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "metadata": "{}",
    "created_by": "",
    "id": "4fa74af9-714b-5a52-a6e5-9ece323bf24b",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "profile_id": "7ae95f83-6054-527d-b62e-35b5f3e06ac6",
    "title": "3ü title foreign",
    "payload": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "status": "3ü status foreign",
    "generated_xml": "3ü generated_xml foreign",
    "validation_report": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "submitted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by foreign",
    "id": "e42db687-d1a0-5e53-9a1a-be3af32e88a8",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "profile_id": "89a4ee91-f263-5150-9b77-5d63fe84c70b",
    "title": "4ü title foreign",
    "payload": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "status": "4ü status foreign",
    "generated_xml": "4ü generated_xml foreign",
    "validation_report": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "submitted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by foreign",
    "id": "0588c8fe-17fb-5d0d-a8d4-53ce47742a6c",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "profile_id": "1e882b9f-2154-555d-9615-c5d6c4a08d4f",
    "title": "0ü title archived",
    "payload": "{}",
    "status": "draft",
    "generated_xml": "0ü generated_xml archived",
    "validation_report": "{}",
    "submitted_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "metadata": "{}",
    "created_by": "0ü created_by archived",
    "id": "4f5c2de7-7e55-5a0c-9053-692aad79c44e",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "profile_id": "d7b245fa-e57b-5ba2-a72e-527cb8dff3bb",
    "title": "1ü title archived",
    "payload": "{}",
    "status": "draft",
    "generated_xml": null,
    "validation_report": null,
    "submitted_at": null,
    "metadata": "{}",
    "created_by": null,
    "id": "e9024442-b9a1-5f5f-a188-8f722db24a7f",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "profile_id": "c6bada47-0722-598f-8fd7-ddbead169184",
    "title": "2ü title archived",
    "payload": "{}",
    "status": "draft",
    "generated_xml": "",
    "validation_report": "{}",
    "submitted_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "metadata": "{}",
    "created_by": "",
    "id": "b20f89b1-6419-5335-9b60-6d083d4091c4",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "profile_id": "7ae95f83-6054-527d-b62e-35b5f3e06ac6",
    "title": "3ü title archived",
    "payload": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "status": "3ü status archived",
    "generated_xml": "3ü generated_xml archived",
    "validation_report": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "submitted_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by archived",
    "id": "d1edd47c-c23c-5491-b47a-27524d778152",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "profile_id": "89a4ee91-f263-5150-9b77-5d63fe84c70b",
    "title": "4ü title archived",
    "payload": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "status": "4ü status archived",
    "generated_xml": "4ü generated_xml archived",
    "validation_report": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "submitted_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by archived",
    "id": "02d46c81-320b-510b-9b13-f5a4cd7da4d6",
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
   "name": "get_profile: row 0",
   "path": "/api/v1/authority-submission/profiles/1e882b9f-2154-555d-9615-c5d6c4a08d4f/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_profile: row 1",
   "path": "/api/v1/authority-submission/profiles/d7b245fa-e57b-5ba2-a72e-527cb8dff3bb/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_profile: row 2",
   "path": "/api/v1/authority-submission/profiles/c6bada47-0722-598f-8fd7-ddbead169184/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_profile: row 3",
   "path": "/api/v1/authority-submission/profiles/7ae95f83-6054-527d-b62e-35b5f3e06ac6/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_profile: row 4",
   "path": "/api/v1/authority-submission/profiles/89a4ee91-f263-5150-9b77-5d63fe84c70b/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_profile: an unknown id",
   "path": "/api/v1/authority-submission/profiles/415abcc5-3691-538b-98b5-378b5eed1487/",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_profile: no id",
   "path": "/api/v1/authority-submission/profiles/nothing/",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_profile: an unknown parameter",
   "path": "/api/v1/authority-submission/profiles/1e882b9f-2154-555d-9615-c5d6c4a08d4f/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_submissions: all rows",
   "path": "/api/v1/authority-submission/submissions/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_submissions: status = 'draft'",
   "path": "/api/v1/authority-submission/submissions/?project_id={shared}&status=draft",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_submissions: status = 'ü'",
   "path": "/api/v1/authority-submission/submissions/?project_id={shared}&status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_submissions: status = 'no such text'",
   "path": "/api/v1/authority-submission/submissions/?project_id={shared}&status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_submissions: status = '%'",
   "path": "/api/v1/authority-submission/submissions/?project_id={shared}&status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_submissions: status = ''",
   "path": "/api/v1/authority-submission/submissions/?project_id={shared}&status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_submissions: profile_id of a row",
   "path": "/api/v1/authority-submission/submissions/?project_id={shared}&profile_id=1e882b9f-2154-555d-9615-c5d6c4a08d4f",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_submissions: profile_id of nothing",
   "path": "/api/v1/authority-submission/submissions/?project_id={shared}&profile_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_submissions: bad profile_id='nothing'",
   "path": "/api/v1/authority-submission/submissions/?project_id={shared}&profile_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_submissions: bad profile_id=''",
   "path": "/api/v1/authority-submission/submissions/?project_id={shared}&profile_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_submissions: an unknown parameter",
   "path": "/api/v1/authority-submission/submissions/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_submission: row 0",
   "path": "/api/v1/authority-submission/submissions/0f0a6912-fbbb-5284-b556-8ecdf2ab8385/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_submission: row 1",
   "path": "/api/v1/authority-submission/submissions/ac90bfe3-78d5-5f7f-9421-bd376a2fc2b6/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_submission: row 2",
   "path": "/api/v1/authority-submission/submissions/d70567aa-106a-5575-b9ee-ce917378414a/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_submission: row 3",
   "path": "/api/v1/authority-submission/submissions/1ab57666-1a6c-58a7-9960-84a380036f57/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_submission: row 4",
   "path": "/api/v1/authority-submission/submissions/3c12ff89-7475-5e65-9b09-32f94a5418f9/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_submission: a row of a foreign project",
   "path": "/api/v1/authority-submission/submissions/fc096e58-c530-55f7-9ace-bd39f952af0b/",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_submission: an unknown id",
   "path": "/api/v1/authority-submission/submissions/98e27162-cbc1-5fcf-95b3-6e88b0ba37e2/",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_submission: no id",
   "path": "/api/v1/authority-submission/submissions/nothing/",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_submission: an unknown parameter",
   "path": "/api/v1/authority-submission/submissions/0f0a6912-fbbb-5284-b556-8ecdf2ab8385/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
