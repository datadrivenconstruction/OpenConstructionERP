"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_project_route_assessment": [
   {
    "project_id": "{shared}",
    "work_type": "0ü work_type shared",
    "criteria": "{}",
    "determined_route": "undetermined",
    "rationale": "",
    "confidence": 0.1,
    "status": "draft",
    "classified_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "classified_by": "0ü classified_by shared",
    "metadata": "{}",
    "id": "ba8837e7-70c6-5ccd-b9cc-1c89bc3ada4a",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "work_type": "1ü work_type shared",
    "criteria": "{}",
    "determined_route": "undetermined",
    "rationale": "",
    "confidence": 0.0,
    "status": "draft",
    "classified_at": null,
    "classified_by": null,
    "metadata": "{}",
    "id": "daff7c27-dc3d-5af1-8d88-d2a2364e0947",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "work_type": "2ü work_type shared",
    "criteria": "{}",
    "determined_route": "undetermined",
    "rationale": "",
    "confidence": 0.0,
    "status": "draft",
    "classified_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "classified_by": "",
    "metadata": "{}",
    "id": "9c238b03-f54d-5621-8532-108bd866cba0",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "work_type": "3ü work_type shared",
    "criteria": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "determined_route": "3ü determined_route shared",
    "rationale": "3ü rationale shared",
    "confidence": 12345.678,
    "status": "3ü status shared",
    "classified_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "classified_by": "3ü classified_by shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "71922fdf-058e-5de3-8f63-5df9225d2539",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "work_type": "4ü work_type shared",
    "criteria": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "determined_route": "4ü determined_route shared",
    "rationale": "4ü rationale shared",
    "confidence": -2.5,
    "status": "4ü status shared",
    "classified_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "classified_by": "4ü classified_by shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "3b62e316-2fde-516d-ba04-29ca851de044",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "work_type": "0ü work_type own",
    "criteria": "{}",
    "determined_route": "undetermined",
    "rationale": "",
    "confidence": 0.1,
    "status": "draft",
    "classified_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "classified_by": "0ü classified_by own",
    "metadata": "{}",
    "id": "17c96109-d723-5a11-b7ca-8b0a193d07eb",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "work_type": "1ü work_type own",
    "criteria": "{}",
    "determined_route": "undetermined",
    "rationale": "",
    "confidence": 0.0,
    "status": "draft",
    "classified_at": null,
    "classified_by": null,
    "metadata": "{}",
    "id": "787284f0-6363-5b91-897d-dc39e0c5672b",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "work_type": "2ü work_type own",
    "criteria": "{}",
    "determined_route": "undetermined",
    "rationale": "",
    "confidence": 0.0,
    "status": "draft",
    "classified_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "classified_by": "",
    "metadata": "{}",
    "id": "9306193b-9cc5-5d00-8be1-7cf34b28f384",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "work_type": "3ü work_type own",
    "criteria": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "determined_route": "3ü determined_route own",
    "rationale": "3ü rationale own",
    "confidence": 12345.678,
    "status": "3ü status own",
    "classified_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "classified_by": "3ü classified_by own",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "730b571a-91cd-54ac-95cc-c485b3312852",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "work_type": "4ü work_type own",
    "criteria": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "determined_route": "4ü determined_route own",
    "rationale": "4ü rationale own",
    "confidence": -2.5,
    "status": "4ü status own",
    "classified_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "classified_by": "4ü classified_by own",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "06131118-60f7-58e1-9ad9-a20cb68c6bdb",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "work_type": "0ü work_type foreign",
    "criteria": "{}",
    "determined_route": "undetermined",
    "rationale": "",
    "confidence": 0.1,
    "status": "draft",
    "classified_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "classified_by": "0ü classified_by foreign",
    "metadata": "{}",
    "id": "cfe54b46-c1e7-522f-81e8-0a30659e6dbe",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "work_type": "1ü work_type foreign",
    "criteria": "{}",
    "determined_route": "undetermined",
    "rationale": "",
    "confidence": 0.0,
    "status": "draft",
    "classified_at": null,
    "classified_by": null,
    "metadata": "{}",
    "id": "5545ce1b-13b3-5dd8-bd95-8d0b54860b8f",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "work_type": "2ü work_type foreign",
    "criteria": "{}",
    "determined_route": "undetermined",
    "rationale": "",
    "confidence": 0.0,
    "status": "draft",
    "classified_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "classified_by": "",
    "metadata": "{}",
    "id": "bd305184-f84a-527e-b383-e79a3ad4e4d6",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "work_type": "3ü work_type foreign",
    "criteria": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "determined_route": "3ü determined_route foreign",
    "rationale": "3ü rationale foreign",
    "confidence": 12345.678,
    "status": "3ü status foreig",
    "classified_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "classified_by": "3ü classified_by foreign",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "68cd3b5b-4b61-5dea-b2ac-aa41a1a1f345",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "work_type": "4ü work_type foreign",
    "criteria": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "determined_route": "4ü determined_route foreign",
    "rationale": "4ü rationale foreign",
    "confidence": -2.5,
    "status": "4ü status foreig",
    "classified_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "classified_by": "4ü classified_by foreign",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "cb98f093-84ff-5ad7-88db-78d6377c4073",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "work_type": "0ü work_type archived",
    "criteria": "{}",
    "determined_route": "undetermined",
    "rationale": "",
    "confidence": 0.1,
    "status": "draft",
    "classified_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "classified_by": "0ü classified_by archived",
    "metadata": "{}",
    "id": "cf9887f0-d7b6-5025-9edf-929626c22686",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "work_type": "1ü work_type archived",
    "criteria": "{}",
    "determined_route": "undetermined",
    "rationale": "",
    "confidence": 0.0,
    "status": "draft",
    "classified_at": null,
    "classified_by": null,
    "metadata": "{}",
    "id": "eca8b9c2-f37d-5617-9eea-c4c1d603503e",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "work_type": "2ü work_type archived",
    "criteria": "{}",
    "determined_route": "undetermined",
    "rationale": "",
    "confidence": 0.0,
    "status": "draft",
    "classified_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "classified_by": "",
    "metadata": "{}",
    "id": "096c7c9b-f50d-56dc-b6e7-3df93760e3bf",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "work_type": "3ü work_type archived",
    "criteria": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "determined_route": "3ü determined_route archived",
    "rationale": "3ü rationale archived",
    "confidence": 12345.678,
    "status": "3ü status archiv",
    "classified_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "classified_by": "3ü classified_by archived",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "d55c5861-bf2a-5283-bbe2-1fe94131fb65",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "work_type": "4ü work_type archived",
    "criteria": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "determined_route": "4ü determined_route archived",
    "rationale": "4ü rationale archived",
    "confidence": -2.5,
    "status": "4ü status archiv",
    "classified_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "classified_by": "4ü classified_by archived",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "a779831c-2039-5e0e-930e-538bfdd69849",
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
   "name": "list_assessments: all rows",
   "path": "/api/v1/project-route/assessments?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_assessments: status = 'draft'",
   "path": "/api/v1/project-route/assessments?project_id={shared}&status=draft",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_assessments: status = 'ü'",
   "path": "/api/v1/project-route/assessments?project_id={shared}&status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_assessments: status = 'no such text'",
   "path": "/api/v1/project-route/assessments?project_id={shared}&status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_assessments: status = '%'",
   "path": "/api/v1/project-route/assessments?project_id={shared}&status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_assessments: status = ''",
   "path": "/api/v1/project-route/assessments?project_id={shared}&status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_assessments: work_type = '0ü work_type shared'",
   "path": "/api/v1/project-route/assessments?project_id={shared}&work_type=0%C3%BC%20work_type%20shared",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_assessments: work_type = 'ü'",
   "path": "/api/v1/project-route/assessments?project_id={shared}&work_type=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_assessments: work_type = 'no such text'",
   "path": "/api/v1/project-route/assessments?project_id={shared}&work_type=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_assessments: work_type = '%'",
   "path": "/api/v1/project-route/assessments?project_id={shared}&work_type=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_assessments: work_type = ''",
   "path": "/api/v1/project-route/assessments?project_id={shared}&work_type=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_assessments: an unknown parameter",
   "path": "/api/v1/project-route/assessments?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_assessment: row 0",
   "path": "/api/v1/project-route/assessments/ba8837e7-70c6-5ccd-b9cc-1c89bc3ada4a",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_assessment: row 1",
   "path": "/api/v1/project-route/assessments/daff7c27-dc3d-5af1-8d88-d2a2364e0947",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_assessment: row 2",
   "path": "/api/v1/project-route/assessments/9c238b03-f54d-5621-8532-108bd866cba0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_assessment: row 3",
   "path": "/api/v1/project-route/assessments/71922fdf-058e-5de3-8f63-5df9225d2539",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_assessment: row 4",
   "path": "/api/v1/project-route/assessments/3b62e316-2fde-516d-ba04-29ca851de044",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_assessment: a row of a foreign project",
   "path": "/api/v1/project-route/assessments/17c96109-d723-5a11-b7ca-8b0a193d07eb",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_assessment: an unknown id",
   "path": "/api/v1/project-route/assessments/1e41e40e-7b74-55f8-877c-05db485ee063",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_assessment: no id",
   "path": "/api/v1/project-route/assessments/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_assessment: an unknown parameter",
   "path": "/api/v1/project-route/assessments/ba8837e7-70c6-5ccd-b9cc-1c89bc3ada4a?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
