"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_project_skills_skill": [
   {
    "project_id": "{shared}",
    "key": "0ü key shared",
    "kind": "custom",
    "title": "0ü title shared",
    "rule": "{}",
    "instructions": "",
    "examples": "[]",
    "tags": "[]",
    "priority": 7,
    "is_active": true,
    "version": 7,
    "source": "custom",
    "updated_by": "0cd5767b-2aa6-5b80-a1af-370ef7735a26",
    "id": "783805ab-7acf-5d21-918e-f0902cca53e2",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "key": "1ü key shared",
    "kind": "custom",
    "title": "1ü title shared",
    "rule": "{}",
    "instructions": "",
    "examples": "[]",
    "tags": "[]",
    "priority": 0,
    "is_active": false,
    "version": 0,
    "source": "custom",
    "updated_by": null,
    "id": "0229d86d-3a4b-5c93-b94f-efb88e6e3110",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "key": "2ü key shared",
    "kind": "custom",
    "title": "2ü title shared",
    "rule": "{}",
    "instructions": "",
    "examples": "[]",
    "tags": "[]",
    "priority": 0,
    "is_active": true,
    "version": 0,
    "source": "custom",
    "updated_by": "c6fe6499-b30d-5b42-afc3-8e50423f78ab",
    "id": "9ca5fe0c-a015-53e0-9a03-0323a86d7e50",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "key": "3ü key shared",
    "kind": "3ü kind shared",
    "title": "3ü title shared",
    "rule": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "instructions": "3ü instructions shared",
    "examples": "[]",
    "tags": "[\"b\", \"ä\", \"\"]",
    "priority": 2147483647,
    "is_active": false,
    "version": 2147483647,
    "source": "3ü source shared",
    "updated_by": "8e9a8815-f8be-5f17-a70c-8cf6e7d46dfe",
    "id": "0c39c883-a2e6-5cb5-a6c0-71b505eba710",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "key": "4ü key shared",
    "kind": "4ü kind shared",
    "title": "4ü title shared",
    "rule": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "instructions": "4ü instructions shared",
    "examples": "[]",
    "tags": "[]",
    "priority": -3,
    "is_active": true,
    "version": -3,
    "source": "4ü source shared",
    "updated_by": "96bb7458-200a-5309-b27a-1f42d51243c2",
    "id": "b5880faf-d6d4-5231-b07d-4af9b86fe3ac",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "key": "0ü key own",
    "kind": "custom",
    "title": "0ü title own",
    "rule": "{}",
    "instructions": "",
    "examples": "[]",
    "tags": "[]",
    "priority": 7,
    "is_active": true,
    "version": 7,
    "source": "custom",
    "updated_by": "d0b0428c-c00a-56e5-935c-41ad3d4fa328",
    "id": "48f7e62f-c7a9-5f02-82a4-7412da944982",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "key": "1ü key own",
    "kind": "custom",
    "title": "1ü title own",
    "rule": "{}",
    "instructions": "",
    "examples": "[]",
    "tags": "[]",
    "priority": 0,
    "is_active": false,
    "version": 0,
    "source": "custom",
    "updated_by": null,
    "id": "c0d07687-9f21-5a49-8379-bf8181733793",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "key": "2ü key own",
    "kind": "custom",
    "title": "2ü title own",
    "rule": "{}",
    "instructions": "",
    "examples": "[]",
    "tags": "[]",
    "priority": 0,
    "is_active": true,
    "version": 0,
    "source": "custom",
    "updated_by": "2082c789-e8d4-52d4-bf04-1de7104d8c2b",
    "id": "6b1452e5-1831-5998-8a92-57c43a20cf8b",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "key": "3ü key own",
    "kind": "3ü kind own",
    "title": "3ü title own",
    "rule": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "instructions": "3ü instructions own",
    "examples": "[]",
    "tags": "[\"b\", \"ä\", \"\"]",
    "priority": 2147483647,
    "is_active": false,
    "version": 2147483647,
    "source": "3ü source own",
    "updated_by": "86ca2903-0d2d-53c3-a6b2-741b06081b76",
    "id": "196498c5-5cd3-517d-8870-d8b0896c9bcc",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "key": "4ü key own",
    "kind": "4ü kind own",
    "title": "4ü title own",
    "rule": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "instructions": "4ü instructions own",
    "examples": "[]",
    "tags": "[]",
    "priority": -3,
    "is_active": true,
    "version": -3,
    "source": "4ü source own",
    "updated_by": "7553a5cb-9af7-5b2c-b2b3-b4a484a8747d",
    "id": "c478ba6d-a17d-5ac3-9743-abc8963ee316",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "key": "0ü key foreign",
    "kind": "custom",
    "title": "0ü title foreign",
    "rule": "{}",
    "instructions": "",
    "examples": "[]",
    "tags": "[]",
    "priority": 7,
    "is_active": true,
    "version": 7,
    "source": "custom",
    "updated_by": "a1693a29-f93b-546c-a535-095bc9a4be28",
    "id": "6875d7a9-459f-5d34-8b14-f80a0670a9fe",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "key": "1ü key foreign",
    "kind": "custom",
    "title": "1ü title foreign",
    "rule": "{}",
    "instructions": "",
    "examples": "[]",
    "tags": "[]",
    "priority": 0,
    "is_active": false,
    "version": 0,
    "source": "custom",
    "updated_by": null,
    "id": "06eb3b95-f4b8-5ca6-9970-d87ff7d9d521",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "key": "2ü key foreign",
    "kind": "custom",
    "title": "2ü title foreign",
    "rule": "{}",
    "instructions": "",
    "examples": "[]",
    "tags": "[]",
    "priority": 0,
    "is_active": true,
    "version": 0,
    "source": "custom",
    "updated_by": "e8743c12-8b0c-5c18-9a71-713602dfd949",
    "id": "afad0560-ee8b-5817-a999-4b3b562a4d79",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "key": "3ü key foreign",
    "kind": "3ü kind foreign",
    "title": "3ü title foreign",
    "rule": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "instructions": "3ü instructions foreign",
    "examples": "[]",
    "tags": "[\"b\", \"ä\", \"\"]",
    "priority": 2147483647,
    "is_active": false,
    "version": 2147483647,
    "source": "3ü source foreign",
    "updated_by": "e3f92288-daaa-5f5f-ba6f-054b81045b7e",
    "id": "ce4ef27c-9e4b-5e94-bf0a-aeabb9bbd62b",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "key": "4ü key foreign",
    "kind": "4ü kind foreign",
    "title": "4ü title foreign",
    "rule": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "instructions": "4ü instructions foreign",
    "examples": "[]",
    "tags": "[]",
    "priority": -3,
    "is_active": true,
    "version": -3,
    "source": "4ü source foreign",
    "updated_by": "0f174741-fc1b-5690-ad6f-c7435829014f",
    "id": "0a72d93c-f592-5035-954b-abede7a7cb92",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "key": "0ü key archived",
    "kind": "custom",
    "title": "0ü title archived",
    "rule": "{}",
    "instructions": "",
    "examples": "[]",
    "tags": "[]",
    "priority": 7,
    "is_active": true,
    "version": 7,
    "source": "custom",
    "updated_by": "1cb2f15e-59e0-58ef-87a2-5eb5098555f8",
    "id": "655a74dc-e093-5aeb-9be5-8c8c67d7f70e",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "key": "1ü key archived",
    "kind": "custom",
    "title": "1ü title archived",
    "rule": "{}",
    "instructions": "",
    "examples": "[]",
    "tags": "[]",
    "priority": 0,
    "is_active": false,
    "version": 0,
    "source": "custom",
    "updated_by": null,
    "id": "dad84ffd-56cf-5d05-9061-e6acc6ea9201",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "key": "2ü key archived",
    "kind": "custom",
    "title": "2ü title archived",
    "rule": "{}",
    "instructions": "",
    "examples": "[]",
    "tags": "[]",
    "priority": 0,
    "is_active": true,
    "version": 0,
    "source": "custom",
    "updated_by": "d021775b-c6ec-5398-a3af-0d4e3bd8abf0",
    "id": "6ce3bb37-d27d-5d4a-a1dd-0d06374ffddc",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "key": "3ü key archived",
    "kind": "3ü kind archived",
    "title": "3ü title archived",
    "rule": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "instructions": "3ü instructions archived",
    "examples": "[]",
    "tags": "[\"b\", \"ä\", \"\"]",
    "priority": 2147483647,
    "is_active": false,
    "version": 2147483647,
    "source": "3ü source archived",
    "updated_by": "40a6bdfe-0958-5892-b1af-2edc18579c06",
    "id": "e3b01f25-5c3e-5b46-9841-3b109799ab76",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "key": "4ü key archived",
    "kind": "4ü kind archived",
    "title": "4ü title archived",
    "rule": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "instructions": "4ü instructions archived",
    "examples": "[]",
    "tags": "[]",
    "priority": -3,
    "is_active": true,
    "version": -3,
    "source": "4ü source archived",
    "updated_by": "7edbff68-4683-59a8-b005-d61cb8f78269",
    "id": "40993fb5-fc9c-50f8-82f6-abeb8b6b7257",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_project_skills_version": [
   {
    "skill_id": "783805ab-7acf-5d21-918e-f0902cca53e2",
    "project_id": "{shared}",
    "version": 7,
    "snapshot": "{}",
    "changed_by": "309c5238-e3d9-5af2-84ad-facd0733c9f9",
    "change_note": "",
    "id": "6ae76d9d-344d-5c94-b7b9-42de0b71b8b6",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "skill_id": "0229d86d-3a4b-5c93-b94f-efb88e6e3110",
    "project_id": "{shared}",
    "version": 0,
    "snapshot": "{}",
    "changed_by": null,
    "change_note": "",
    "id": "b6e7b030-736a-5ea9-87e2-07c8c5e7d40d",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "skill_id": "9ca5fe0c-a015-53e0-9a03-0323a86d7e50",
    "project_id": "{shared}",
    "version": 0,
    "snapshot": "{}",
    "changed_by": "806832ae-759f-52db-8a46-06bdcb7734f5",
    "change_note": "",
    "id": "9ed9b244-f17d-5eec-b3af-1fda02e2d851",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "skill_id": "0c39c883-a2e6-5cb5-a6c0-71b505eba710",
    "project_id": "{shared}",
    "version": 2147483647,
    "snapshot": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "changed_by": "fa775134-d5d7-519f-9202-84e62f5b1c36",
    "change_note": "3ü change_note shared",
    "id": "eec42331-d8d2-57e8-81ba-20c2e431025c",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "skill_id": "b5880faf-d6d4-5231-b07d-4af9b86fe3ac",
    "project_id": "{shared}",
    "version": -3,
    "snapshot": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "changed_by": "4065d367-a9b0-5820-a9fa-ece3de271717",
    "change_note": "4ü change_note shared",
    "id": "b7986146-3bfc-58a5-8bb8-a1326e9cd3e1",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "skill_id": "48f7e62f-c7a9-5f02-82a4-7412da944982",
    "project_id": "{own}",
    "version": 7,
    "snapshot": "{}",
    "changed_by": "b0d768dc-3b1d-537c-9081-2901e1167fee",
    "change_note": "",
    "id": "22dca1e9-df5f-50cb-8d0b-49e2b73b91d4",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "skill_id": "c0d07687-9f21-5a49-8379-bf8181733793",
    "project_id": "{own}",
    "version": 0,
    "snapshot": "{}",
    "changed_by": null,
    "change_note": "",
    "id": "f0958c77-c8cc-51af-9a03-9dcb2447bfc2",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "skill_id": "6b1452e5-1831-5998-8a92-57c43a20cf8b",
    "project_id": "{own}",
    "version": 0,
    "snapshot": "{}",
    "changed_by": "2c8da9c9-d309-5ed2-90dd-3770764a8625",
    "change_note": "",
    "id": "ef46f499-bddd-5add-86d8-12fde8cdefc9",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "skill_id": "196498c5-5cd3-517d-8870-d8b0896c9bcc",
    "project_id": "{own}",
    "version": 2147483647,
    "snapshot": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "changed_by": "8b3a6934-d666-57b8-afa1-8ea612a3ed67",
    "change_note": "3ü change_note own",
    "id": "dd26e24c-b79f-5b54-bd01-785999531e88",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "skill_id": "c478ba6d-a17d-5ac3-9743-abc8963ee316",
    "project_id": "{own}",
    "version": -3,
    "snapshot": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "changed_by": "c6dedc4c-df19-584a-893e-bc4437e17d9f",
    "change_note": "4ü change_note own",
    "id": "a00d767f-e15d-58c7-95b2-e97dacdd2ab8",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "skill_id": "6875d7a9-459f-5d34-8b14-f80a0670a9fe",
    "project_id": "{foreign}",
    "version": 7,
    "snapshot": "{}",
    "changed_by": "4781f57e-09f0-5359-9156-0a829eaee7d5",
    "change_note": "",
    "id": "faa14733-212a-53c7-bd80-9aad1fe05c06",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "skill_id": "06eb3b95-f4b8-5ca6-9970-d87ff7d9d521",
    "project_id": "{foreign}",
    "version": 0,
    "snapshot": "{}",
    "changed_by": null,
    "change_note": "",
    "id": "b8627c2d-da3a-54b1-a134-461d868defbf",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "skill_id": "afad0560-ee8b-5817-a999-4b3b562a4d79",
    "project_id": "{foreign}",
    "version": 0,
    "snapshot": "{}",
    "changed_by": "70d3d7dc-c86f-559e-a565-a8e5bbcc915d",
    "change_note": "",
    "id": "f022b288-e80f-5faf-980f-142b7335acf1",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "skill_id": "ce4ef27c-9e4b-5e94-bf0a-aeabb9bbd62b",
    "project_id": "{foreign}",
    "version": 2147483647,
    "snapshot": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "changed_by": "b6293adf-a62a-50d7-8f56-42f10a8f55b6",
    "change_note": "3ü change_note foreign",
    "id": "b21fbfbd-f6c4-5d37-9e4e-a9a36360f1f1",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "skill_id": "0a72d93c-f592-5035-954b-abede7a7cb92",
    "project_id": "{foreign}",
    "version": -3,
    "snapshot": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "changed_by": "ed950c17-14d9-5f83-9705-e9cfa9af2496",
    "change_note": "4ü change_note foreign",
    "id": "85204698-0073-5f4e-9612-ecc173c1fee7",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "skill_id": "655a74dc-e093-5aeb-9be5-8c8c67d7f70e",
    "project_id": "{archived}",
    "version": 7,
    "snapshot": "{}",
    "changed_by": "9e9fe515-27e9-5cdf-8b6a-689c3de39a0e",
    "change_note": "",
    "id": "49a93cb3-702d-5ecc-ac39-be498eb7e5a7",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "skill_id": "dad84ffd-56cf-5d05-9061-e6acc6ea9201",
    "project_id": "{archived}",
    "version": 0,
    "snapshot": "{}",
    "changed_by": null,
    "change_note": "",
    "id": "5d5ede2c-0ec8-511e-8241-9630fcbabbae",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "skill_id": "6ce3bb37-d27d-5d4a-a1dd-0d06374ffddc",
    "project_id": "{archived}",
    "version": 0,
    "snapshot": "{}",
    "changed_by": "42e555b5-d97c-559b-a56d-3fed4c5505f2",
    "change_note": "",
    "id": "1be811a3-57b1-5058-87f8-fcb63daee153",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "skill_id": "e3b01f25-5c3e-5b46-9841-3b109799ab76",
    "project_id": "{archived}",
    "version": 2147483647,
    "snapshot": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "changed_by": "65cd130c-592c-5f44-bc13-f0b38603511e",
    "change_note": "3ü change_note archived",
    "id": "1a9b5b44-4675-5b86-a511-16c85fa83f17",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "skill_id": "40993fb5-fc9c-50f8-82f6-abeb8b6b7257",
    "project_id": "{archived}",
    "version": -3,
    "snapshot": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "changed_by": "3fbd8a3d-1363-5311-b354-ad19f8a9f17f",
    "change_note": "4ü change_note archived",
    "id": "9fedbaf8-9a37-5f60-bb55-3b4a9b903bb1",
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
   "name": "get_skill: row 0",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_skill: row 1",
   "path": "/api/v1/project-skills/0229d86d-3a4b-5c93-b94f-efb88e6e3110",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_skill: row 2",
   "path": "/api/v1/project-skills/9ca5fe0c-a015-53e0-9a03-0323a86d7e50",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_skill: row 3",
   "path": "/api/v1/project-skills/0c39c883-a2e6-5cb5-a6c0-71b505eba710",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_skill: row 4",
   "path": "/api/v1/project-skills/b5880faf-d6d4-5231-b07d-4af9b86fe3ac",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_skill: a row of a foreign project",
   "path": "/api/v1/project-skills/48f7e62f-c7a9-5f02-82a4-7412da944982",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_skill: an unknown id",
   "path": "/api/v1/project-skills/2f2f0fb9-bff3-5bac-b42b-7b785da08ea5",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_skill: no id",
   "path": "/api/v1/project-skills/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_skill: an unknown parameter",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: row 0",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: row 1",
   "path": "/api/v1/project-skills/0229d86d-3a4b-5c93-b94f-efb88e6e3110/versions",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: row 2",
   "path": "/api/v1/project-skills/9ca5fe0c-a015-53e0-9a03-0323a86d7e50/versions",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: row 3",
   "path": "/api/v1/project-skills/0c39c883-a2e6-5cb5-a6c0-71b505eba710/versions",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: row 4",
   "path": "/api/v1/project-skills/b5880faf-d6d4-5231-b07d-4af9b86fe3ac/versions",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: a row of a foreign project",
   "path": "/api/v1/project-skills/48f7e62f-c7a9-5f02-82a4-7412da944982/versions",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "skill_versions: an unknown id",
   "path": "/api/v1/project-skills/49933a30-cf09-5d20-b6be-514844e74636/versions",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "skill_versions: no id",
   "path": "/api/v1/project-skills/nothing/versions",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "skill_versions: offset = 0",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: offset = 2",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: offset = 1000",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: bad offset='-1'",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "skill_versions: bad offset='x'",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "skill_versions: bad offset='1.5'",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "skill_versions: bad offset=''",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "skill_versions: limit = 1",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: limit = 2",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: limit = 500",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?limit=500",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: bad limit='0'",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "skill_versions: bad limit='501'",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?limit=501",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "skill_versions: bad limit='x'",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "skill_versions: bad limit='1.5'",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "skill_versions: bad limit=''",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "skill_versions: second page of one",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: behind the last page",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "skill_versions: an unknown parameter",
   "path": "/api/v1/project-skills/783805ab-7acf-5d21-918e-f0902cca53e2/versions?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
