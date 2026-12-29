"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_resources_resource": [
   {
    "code": "0ü code shared",
    "name": "0ü name shared",
    "resource_type": "person",
    "home_project_id": "{shared}",
    "contact_id": "ce08626f-f5ca-5ebc-8ce8-0f31f34a6839",
    "payroll_ref": "0ü payroll_ref shared",
    "default_cost_rate": {
     "decimal": "1.5"
    },
    "currency": "",
    "capacity_percent": 7,
    "status": "active",
    "avatar_url": "0ü avatar_url shared",
    "notes": "",
    "metadata": "{}",
    "id": "8967fcd0-2573-5e08-8930-d00bd715f275",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "code": "1ü code shared",
    "name": "1ü name shared",
    "resource_type": "person",
    "home_project_id": null,
    "contact_id": null,
    "payroll_ref": null,
    "default_cost_rate": {
     "decimal": "0"
    },
    "currency": "",
    "capacity_percent": null,
    "status": "active",
    "avatar_url": null,
    "notes": "",
    "metadata": "{}",
    "id": "a76c3163-f037-50a0-b919-c93a81d63355",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "code": "2ü code shared",
    "name": "2ü name shared",
    "resource_type": "person",
    "home_project_id": "{shared}",
    "contact_id": "6d834648-d33b-5420-b8f4-30f7807968ca",
    "payroll_ref": "",
    "default_cost_rate": {
     "decimal": "0"
    },
    "currency": "",
    "capacity_percent": 0,
    "status": "active",
    "avatar_url": "",
    "notes": "",
    "metadata": "{}",
    "id": "5fad6e9e-64c6-5b8d-9745-45cdf8a298cc",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "code": "3ü code shared",
    "name": "3ü name shared",
    "resource_type": "3ü resource_type shared",
    "home_project_id": "{shared}",
    "contact_id": "4d8fef07-c498-58ae-9351-ad707bea271c",
    "payroll_ref": "3ü payroll_ref shared",
    "default_cost_rate": {
     "decimal": "99999999999999"
    },
    "currency": "3ü ",
    "capacity_percent": 2147483647,
    "status": "3ü status shared",
    "avatar_url": "3ü avatar_url shared",
    "notes": "3ü notes shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "1e561abb-ce29-5bf0-90ca-8d16c2492a28",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "code": "4ü code shared",
    "name": "4ü name shared",
    "resource_type": "4ü resource_type shared",
    "home_project_id": "{shared}",
    "contact_id": "65acd39f-8ea4-5294-88d0-8d6553ed1394",
    "payroll_ref": "4ü payroll_ref shared",
    "default_cost_rate": {
     "decimal": "-0.01"
    },
    "currency": "4ü ",
    "capacity_percent": -3,
    "status": "4ü status shared",
    "avatar_url": "4ü avatar_url shared",
    "notes": "4ü notes shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "48d0d6eb-070d-5ed5-822d-4c8ea17bd510",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_resources_certification": [
   {
    "resource_id": "8967fcd0-2573-5e08-8930-d00bd715f275",
    "cert_type": "0ü cert_type shared",
    "cert_number": "0ü cert_number shared",
    "issued_by": "0ü issued_by shared",
    "issue_date": "2026-12-01",
    "valid_until": "0ü valid_until share",
    "document_url": "0ü document_url shared",
    "status": "valid",
    "notes": "",
    "metadata": "{}",
    "id": "d93abfcd-1141-5ecd-8cfe-1fd7279a9d07",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "resource_id": "a76c3163-f037-50a0-b919-c93a81d63355",
    "cert_type": "1ü cert_type shared",
    "cert_number": null,
    "issued_by": null,
    "issue_date": null,
    "valid_until": null,
    "document_url": null,
    "status": "valid",
    "notes": "",
    "metadata": "{}",
    "id": "6718e882-7956-5f50-b154-1de91e999694",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "resource_id": "5fad6e9e-64c6-5b8d-9745-45cdf8a298cc",
    "cert_type": "2ü cert_type shared",
    "cert_number": "",
    "issued_by": "",
    "issue_date": "2026-12-03",
    "valid_until": "",
    "document_url": "",
    "status": "valid",
    "notes": "",
    "metadata": "{}",
    "id": "633a2aa7-5043-50c8-97ed-f85245918b2f",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "resource_id": "1e561abb-ce29-5bf0-90ca-8d16c2492a28",
    "cert_type": "3ü cert_type shared",
    "cert_number": "3ü cert_number shared",
    "issued_by": "3ü issued_by shared",
    "issue_date": "2026-12-04",
    "valid_until": "3ü valid_until share",
    "document_url": "3ü document_url shared",
    "status": "3ü status shared",
    "notes": "3ü notes shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "c83792ba-e2ee-5958-9a2d-f6208fa1ccd2",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "resource_id": "48d0d6eb-070d-5ed5-822d-4c8ea17bd510",
    "cert_type": "4ü cert_type shared",
    "cert_number": "4ü cert_number shared",
    "issued_by": "4ü issued_by shared",
    "issue_date": "2026-12-05",
    "valid_until": "4ü valid_until share",
    "document_url": "4ü document_url shared",
    "status": "4ü status shared",
    "notes": "4ü notes shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "40b7c758-7dcd-5ecc-b9c9-24e965ff9595",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_resources_resource_link": [
   {
    "primary_resource_id": "8967fcd0-2573-5e08-8930-d00bd715f275",
    "secondary_resource_id": "8967fcd0-2573-5e08-8930-d00bd715f275",
    "link_type": "buddy",
    "notes": "",
    "metadata": "{}",
    "id": "43b6b9ce-2723-5a74-81f5-0242d84adeea",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "primary_resource_id": "a76c3163-f037-50a0-b919-c93a81d63355",
    "secondary_resource_id": "a76c3163-f037-50a0-b919-c93a81d63355",
    "link_type": "buddy",
    "notes": "",
    "metadata": "{}",
    "id": "c5bd7f5b-a2c5-5cd7-8fdb-ef765f5da47d",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "primary_resource_id": "5fad6e9e-64c6-5b8d-9745-45cdf8a298cc",
    "secondary_resource_id": "5fad6e9e-64c6-5b8d-9745-45cdf8a298cc",
    "link_type": "buddy",
    "notes": "",
    "metadata": "{}",
    "id": "ffc6d953-b9ea-5120-8510-2faa65e83eba",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "primary_resource_id": "1e561abb-ce29-5bf0-90ca-8d16c2492a28",
    "secondary_resource_id": "1e561abb-ce29-5bf0-90ca-8d16c2492a28",
    "link_type": "3ü link_type shared",
    "notes": "3ü notes shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "8f34fed1-737a-524c-a16e-82bfb8b59cbb",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "primary_resource_id": "48d0d6eb-070d-5ed5-822d-4c8ea17bd510",
    "secondary_resource_id": "48d0d6eb-070d-5ed5-822d-4c8ea17bd510",
    "link_type": "4ü link_type shared",
    "notes": "4ü notes shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "525447ef-81bc-56d8-a151-69713738602f",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_resources_skill": [
   {
    "code": "0ü code shared",
    "name": "0ü name shared",
    "category": "trade",
    "description": "",
    "metadata": "{}",
    "id": "7f2194f5-1253-5d3d-8db2-9e7a5752784c",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "code": "1ü code shared",
    "name": "1ü name shared",
    "category": "trade",
    "description": "",
    "metadata": "{}",
    "id": "7df48501-9487-5cf1-9800-0f82210a212d",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "code": "2ü code shared",
    "name": "2ü name shared",
    "category": "trade",
    "description": "",
    "metadata": "{}",
    "id": "ea413b20-9b52-5798-be06-5ca4404ee671",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "code": "3ü code shared",
    "name": "3ü name shared",
    "category": "3ü category shared",
    "description": "3ü description shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "7ce0de55-0b7f-5e55-98ef-fa32d7945e8b",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "code": "4ü code shared",
    "name": "4ü name shared",
    "category": "4ü category shared",
    "description": "4ü description shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "ada71999-bdbc-5a57-b198-e66b325fb5a4",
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
   "name": "list_certifications_for_resource: all rows",
   "path": "/api/v1/resources/certifications/?resource_id=8967fcd0-2573-5e08-8930-d00bd715f275",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications_for_resource: resource_id of a row",
   "path": "/api/v1/resources/certifications/?resource_id=8967fcd0-2573-5e08-8930-d00bd715f275",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications_for_resource: resource_id of nothing",
   "path": "/api/v1/resources/certifications/?resource_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_certifications_for_resource: bad resource_id='nothing'",
   "path": "/api/v1/resources/certifications/?resource_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications_for_resource: bad resource_id=''",
   "path": "/api/v1/resources/certifications/?resource_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications_for_resource: without resource_id",
   "path": "/api/v1/resources/certifications/",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_certifications_for_resource: an unknown parameter",
   "path": "/api/v1/resources/certifications/?resource_id=8967fcd0-2573-5e08-8930-d00bd715f275&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_expiring_certifications: all rows",
   "path": "/api/v1/resources/certifications/expiring",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_expiring_certifications: days = 1",
   "path": "/api/v1/resources/certifications/expiring?days=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_expiring_certifications: days = 2",
   "path": "/api/v1/resources/certifications/expiring?days=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_expiring_certifications: days = 365",
   "path": "/api/v1/resources/certifications/expiring?days=365",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_expiring_certifications: bad days='0'",
   "path": "/api/v1/resources/certifications/expiring?days=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_expiring_certifications: bad days='366'",
   "path": "/api/v1/resources/certifications/expiring?days=366",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_expiring_certifications: bad days='x'",
   "path": "/api/v1/resources/certifications/expiring?days=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_expiring_certifications: bad days='1.5'",
   "path": "/api/v1/resources/certifications/expiring?days=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_expiring_certifications: bad days=''",
   "path": "/api/v1/resources/certifications/expiring?days=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_expiring_certifications: an unknown parameter",
   "path": "/api/v1/resources/certifications/expiring?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_links_for_resource: all rows",
   "path": "/api/v1/resources/links/?resource_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_links_for_resource: resource_id of nothing",
   "path": "/api/v1/resources/links/?resource_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_links_for_resource: bad resource_id='nothing'",
   "path": "/api/v1/resources/links/?resource_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_links_for_resource: bad resource_id=''",
   "path": "/api/v1/resources/links/?resource_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_links_for_resource: without resource_id",
   "path": "/api/v1/resources/links/",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_links_for_resource: an unknown parameter",
   "path": "/api/v1/resources/links/?resource_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: all rows",
   "path": "/api/v1/resources/skills/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: offset = 0",
   "path": "/api/v1/resources/skills/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: offset = 2",
   "path": "/api/v1/resources/skills/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: offset = 1000",
   "path": "/api/v1/resources/skills/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: bad offset='-1'",
   "path": "/api/v1/resources/skills/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_skills: bad offset='x'",
   "path": "/api/v1/resources/skills/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_skills: bad offset='1.5'",
   "path": "/api/v1/resources/skills/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_skills: bad offset=''",
   "path": "/api/v1/resources/skills/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_skills: limit = 1",
   "path": "/api/v1/resources/skills/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: limit = 2",
   "path": "/api/v1/resources/skills/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: limit = 1000",
   "path": "/api/v1/resources/skills/?limit=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: bad limit='0'",
   "path": "/api/v1/resources/skills/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_skills: bad limit='1001'",
   "path": "/api/v1/resources/skills/?limit=1001",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_skills: bad limit='x'",
   "path": "/api/v1/resources/skills/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_skills: bad limit='1.5'",
   "path": "/api/v1/resources/skills/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_skills: bad limit=''",
   "path": "/api/v1/resources/skills/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_skills: category = 'trade'",
   "path": "/api/v1/resources/skills/?category=trade",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: category = 'ü'",
   "path": "/api/v1/resources/skills/?category=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: category = 'no such text'",
   "path": "/api/v1/resources/skills/?category=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: category = '%'",
   "path": "/api/v1/resources/skills/?category=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: category = ''",
   "path": "/api/v1/resources/skills/?category=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: second page of one",
   "path": "/api/v1/resources/skills/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: behind the last page",
   "path": "/api/v1/resources/skills/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_skills: an unknown parameter",
   "path": "/api/v1/resources/skills/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_skill: row 0",
   "path": "/api/v1/resources/skills/7f2194f5-1253-5d3d-8db2-9e7a5752784c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_skill: row 1",
   "path": "/api/v1/resources/skills/7df48501-9487-5cf1-9800-0f82210a212d",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_skill: row 2",
   "path": "/api/v1/resources/skills/ea413b20-9b52-5798-be06-5ca4404ee671",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_skill: row 3",
   "path": "/api/v1/resources/skills/7ce0de55-0b7f-5e55-98ef-fa32d7945e8b",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_skill: row 4",
   "path": "/api/v1/resources/skills/ada71999-bdbc-5a57-b198-e66b325fb5a4",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_skill: an unknown id",
   "path": "/api/v1/resources/skills/a653da20-2ecb-597b-8af2-8d3a5ccaa495",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_skill: no id",
   "path": "/api/v1/resources/skills/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_skill: an unknown parameter",
   "path": "/api/v1/resources/skills/7f2194f5-1253-5d3d-8db2-9e7a5752784c?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
