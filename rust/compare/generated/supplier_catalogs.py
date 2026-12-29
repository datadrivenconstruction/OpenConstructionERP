"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_supplier_catalogs_item_category": [
   {
    "code": "0ü code shared",
    "name": "0ü name shared",
    "parent_id": null,
    "level": 7,
    "classification_ref": "0ü classification_ref shared",
    "id": "8c459e62-f360-58f1-8167-d9ec027073de",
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
    "parent_id": null,
    "level": 0,
    "classification_ref": null,
    "id": "684b4176-8cc7-59d1-b22f-666d01fdcfe6",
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
    "parent_id": null,
    "level": 0,
    "classification_ref": "",
    "id": "d4f6dd49-5977-57c8-8bf0-eae6a8ce5868",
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
    "parent_id": null,
    "level": 2147483647,
    "classification_ref": "3ü classification_ref shared",
    "id": "6ba1c9a6-aaa4-599b-bd3d-f2f2ffcad5ae",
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
    "parent_id": null,
    "level": -3,
    "classification_ref": "4ü classification_ref shared",
    "id": "25c6fd21-ed7d-5fc5-ad7d-85ab38d9a9aa",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_supplier_catalogs_catalog_item": [
   {
    "sku": "0ü sku shared",
    "name": "0ü name shared",
    "description": "0ü description shared",
    "category_id": "8c459e62-f360-58f1-8167-d9ec027073de",
    "unit_of_measure": "pcs",
    "manufacturer": "0ü manufacturer shared",
    "mpn": "0ü mpn shared",
    "spec_json": "{}",
    "hazard_class": "0ü hazard_class shared",
    "shelf_life_days": 7,
    "reorder_point": {
     "decimal": "1.5"
    },
    "gtin": "0ü gtin shared",
    "commodity_code": "0ü commodity_code shared",
    "commodity_scheme": "unspsc",
    "active": true,
    "product_url": "0ü product_url shared",
    "id": "c81bcbc2-72c0-5930-b479-a792caa617d2",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "sku": "1ü sku shared",
    "name": "1ü name shared",
    "description": null,
    "category_id": null,
    "unit_of_measure": "pcs",
    "manufacturer": null,
    "mpn": null,
    "spec_json": "{}",
    "hazard_class": null,
    "shelf_life_days": null,
    "reorder_point": {
     "decimal": "0"
    },
    "gtin": null,
    "commodity_code": null,
    "commodity_scheme": "unspsc",
    "active": false,
    "product_url": null,
    "id": "c94030c8-6c10-56b6-a268-79a2972c97eb",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "sku": "2ü sku shared",
    "name": "2ü name shared",
    "description": "",
    "category_id": "d4f6dd49-5977-57c8-8bf0-eae6a8ce5868",
    "unit_of_measure": "pcs",
    "manufacturer": "",
    "mpn": "",
    "spec_json": "{}",
    "hazard_class": "",
    "shelf_life_days": 0,
    "reorder_point": {
     "decimal": "0"
    },
    "gtin": "",
    "commodity_code": "",
    "commodity_scheme": "unspsc",
    "active": true,
    "product_url": "",
    "id": "fac525c7-addb-5bfa-9194-12be58ccbb7c",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "sku": "3ü sku shared",
    "name": "3ü name shared",
    "description": "3ü description shared",
    "category_id": "6ba1c9a6-aaa4-599b-bd3d-f2f2ffcad5ae",
    "unit_of_measure": "3ü unit_of_measure s",
    "manufacturer": "3ü manufacturer shared",
    "mpn": "3ü mpn shared",
    "spec_json": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "hazard_class": "3ü hazard_class shared",
    "shelf_life_days": 2147483647,
    "reorder_point": {
     "decimal": "99999999999999"
    },
    "gtin": "3ü gtin shared",
    "commodity_code": "3ü commodity_code shared",
    "commodity_scheme": "3ü commodity_sch",
    "active": false,
    "product_url": "3ü product_url shared",
    "id": "69a77c1c-9114-5dad-9c71-96ed6e1153a6",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "sku": "4ü sku shared",
    "name": "4ü name shared",
    "description": "4ü description shared",
    "category_id": "25c6fd21-ed7d-5fc5-ad7d-85ab38d9a9aa",
    "unit_of_measure": "4ü unit_of_measure s",
    "manufacturer": "4ü manufacturer shared",
    "mpn": "4ü mpn shared",
    "spec_json": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "hazard_class": "4ü hazard_class shared",
    "shelf_life_days": -3,
    "reorder_point": {
     "decimal": "-0.01"
    },
    "gtin": "4ü gtin shared",
    "commodity_code": "4ü commodity_code shared",
    "commodity_scheme": "4ü commodity_sch",
    "active": true,
    "product_url": "4ü product_url shared",
    "id": "b47ea858-7b33-5c65-b701-8582375cd74b",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_supplier_catalogs_item_attachment": [
   {
    "catalog_item_id": "c81bcbc2-72c0-5930-b479-a792caa617d2",
    "document_id": "988447b8-d467-53c7-aca0-09d002d7b5f5",
    "project_id": "{shared}",
    "kind": "datasheet",
    "title": "0ü title shared",
    "added_by": "0ü added_by shared",
    "id": "5354fffa-879d-5f99-b3a9-007662d30ec7",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "c94030c8-6c10-56b6-a268-79a2972c97eb",
    "document_id": "55a67529-7f3c-5772-b1fa-1bd205d37d51",
    "project_id": "{shared}",
    "kind": "datasheet",
    "title": "1ü title shared",
    "added_by": null,
    "id": "03fcd6b5-8246-5010-9054-7988c735d42f",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "fac525c7-addb-5bfa-9194-12be58ccbb7c",
    "document_id": "2a8f1c93-b6e1-53ba-83a9-8f861ee1a900",
    "project_id": "{shared}",
    "kind": "datasheet",
    "title": "2ü title shared",
    "added_by": "",
    "id": "072fa289-b3d3-5155-807a-35f8deefc996",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "69a77c1c-9114-5dad-9c71-96ed6e1153a6",
    "document_id": "dcb15eaa-0f51-5447-b7a6-cfbc6e5b64f3",
    "project_id": "{shared}",
    "kind": "3ü kind shared",
    "title": "3ü title shared",
    "added_by": "3ü added_by shared",
    "id": "728b01b8-8968-5080-8f11-326e79e41368",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "catalog_item_id": "b47ea858-7b33-5c65-b701-8582375cd74b",
    "document_id": "cb4f7bba-a4ed-5a58-8727-84898576f7d7",
    "project_id": "{shared}",
    "kind": "4ü kind shared",
    "title": "4ü title shared",
    "added_by": "4ü added_by shared",
    "id": "e72ccd23-1475-529d-b878-9e27aa91e29a",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "c81bcbc2-72c0-5930-b479-a792caa617d2",
    "document_id": "308f67a1-53d2-5e6c-8562-25c4c7d5eb44",
    "project_id": "{own}",
    "kind": "datasheet",
    "title": "0ü title own",
    "added_by": "0ü added_by own",
    "id": "8637a4f5-0b28-521e-92d1-cbbda77fc35a",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "c94030c8-6c10-56b6-a268-79a2972c97eb",
    "document_id": "f74a105f-8127-5eb3-82dd-a12299660f19",
    "project_id": "{own}",
    "kind": "datasheet",
    "title": "1ü title own",
    "added_by": null,
    "id": "c6d1849e-9515-5467-a52a-0f890bb30b61",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "fac525c7-addb-5bfa-9194-12be58ccbb7c",
    "document_id": "4dc29d68-ea1d-5c6f-969e-9e917ba96a7d",
    "project_id": "{own}",
    "kind": "datasheet",
    "title": "2ü title own",
    "added_by": "",
    "id": "53fb0809-c991-57f9-956b-67949da31d11",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "69a77c1c-9114-5dad-9c71-96ed6e1153a6",
    "document_id": "4a765843-9cc1-5421-b677-d7cdec5cdedc",
    "project_id": "{own}",
    "kind": "3ü kind own",
    "title": "3ü title own",
    "added_by": "3ü added_by own",
    "id": "bf9a31e3-684d-52ad-9d0f-396a5a5d1e32",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "catalog_item_id": "b47ea858-7b33-5c65-b701-8582375cd74b",
    "document_id": "b8bf8f04-cb3e-5976-94f3-850e08415158",
    "project_id": "{own}",
    "kind": "4ü kind own",
    "title": "4ü title own",
    "added_by": "4ü added_by own",
    "id": "a9d9a04a-7b76-5dc2-9b66-1c49f1c830f9",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "c81bcbc2-72c0-5930-b479-a792caa617d2",
    "document_id": "f9825faf-d734-5a3c-bd35-8844c5c5520d",
    "project_id": "{foreign}",
    "kind": "datasheet",
    "title": "0ü title foreign",
    "added_by": "0ü added_by foreign",
    "id": "eea382bf-d7fc-5eab-b56f-b2f06992ea85",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "c94030c8-6c10-56b6-a268-79a2972c97eb",
    "document_id": "4c6bf190-fd8b-527f-89e5-3e23fdb40014",
    "project_id": "{foreign}",
    "kind": "datasheet",
    "title": "1ü title foreign",
    "added_by": null,
    "id": "5f053226-4c02-5183-af8c-acc72939387c",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "fac525c7-addb-5bfa-9194-12be58ccbb7c",
    "document_id": "b73505ad-1930-5179-a8f9-7196c4eb7074",
    "project_id": "{foreign}",
    "kind": "datasheet",
    "title": "2ü title foreign",
    "added_by": "",
    "id": "8600d7cb-b3bc-5844-bc24-27de238d9bb1",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "69a77c1c-9114-5dad-9c71-96ed6e1153a6",
    "document_id": "a569c2da-f9fd-5608-b205-c6e596c65319",
    "project_id": "{foreign}",
    "kind": "3ü kind foreign",
    "title": "3ü title foreign",
    "added_by": "3ü added_by foreign",
    "id": "f4d9dd27-74cc-59c5-9224-501a69366a18",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "catalog_item_id": "b47ea858-7b33-5c65-b701-8582375cd74b",
    "document_id": "4ef28406-25c1-5286-86d2-ac64eb43378c",
    "project_id": "{foreign}",
    "kind": "4ü kind foreign",
    "title": "4ü title foreign",
    "added_by": "4ü added_by foreign",
    "id": "28cdea2f-8cd0-5876-bec0-5ed958d49bbf",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "c81bcbc2-72c0-5930-b479-a792caa617d2",
    "document_id": "16be4474-789b-5b79-8732-31bbf2cd5487",
    "project_id": "{archived}",
    "kind": "datasheet",
    "title": "0ü title archived",
    "added_by": "0ü added_by archived",
    "id": "1ed3a7c4-7faf-5ae0-be67-124a6b9320e8",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "c94030c8-6c10-56b6-a268-79a2972c97eb",
    "document_id": "30b836f5-d055-543f-8810-393b73543957",
    "project_id": "{archived}",
    "kind": "datasheet",
    "title": "1ü title archived",
    "added_by": null,
    "id": "3ec95ce3-1c90-5306-977b-eb4bc1446097",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "fac525c7-addb-5bfa-9194-12be58ccbb7c",
    "document_id": "cfefc22a-4fd8-5355-958f-3006e7bdc4e9",
    "project_id": "{archived}",
    "kind": "datasheet",
    "title": "2ü title archived",
    "added_by": "",
    "id": "ad5fd60b-9231-552f-b41d-b6e9c437eee2",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "catalog_item_id": "69a77c1c-9114-5dad-9c71-96ed6e1153a6",
    "document_id": "e2a29add-c5c9-5426-b5ea-50aa3c76d7b7",
    "project_id": "{archived}",
    "kind": "3ü kind archived",
    "title": "3ü title archived",
    "added_by": "3ü added_by archived",
    "id": "56022827-94ac-521d-b8a6-bd4c1d36bd70",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "catalog_item_id": "b47ea858-7b33-5c65-b701-8582375cd74b",
    "document_id": "98f82fd4-c4a7-59df-bd9b-baf5d9e7fc5f",
    "project_id": "{archived}",
    "kind": "4ü kind archived",
    "title": "4ü title archived",
    "added_by": "4ü added_by archived",
    "id": "4fb17392-e232-51b6-891e-54774e20f582",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_supplier_catalogs_commodity_code": [
   {
    "scheme": "unspsc",
    "code": "0ü code shared",
    "name": "0ü name shared",
    "description": "0ü description shared",
    "parent_code": "0ü parent_code shared",
    "level": 7,
    "active": true,
    "id": "cc952005-3d75-5861-a407-291598e3ee43",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "scheme": "unspsc",
    "code": "1ü code shared",
    "name": "1ü name shared",
    "description": null,
    "parent_code": null,
    "level": 0,
    "active": false,
    "id": "40474243-395e-54d7-bf70-f3dd829c16d4",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "scheme": "unspsc",
    "code": "2ü code shared",
    "name": "2ü name shared",
    "description": "",
    "parent_code": "",
    "level": 0,
    "active": true,
    "id": "52183cab-9e88-549a-bc18-5a1e25a0daa9",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "scheme": "3ü scheme shared",
    "code": "3ü code shared",
    "name": "3ü name shared",
    "description": "3ü description shared",
    "parent_code": "3ü parent_code shared",
    "level": 2147483647,
    "active": false,
    "id": "9edbbc34-4e7b-571e-917c-2e4ee7b676c8",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "scheme": "4ü scheme shared",
    "code": "4ü code shared",
    "name": "4ü name shared",
    "description": "4ü description shared",
    "parent_code": "4ü parent_code shared",
    "level": -3,
    "active": true,
    "id": "534b06fd-3bfe-5fda-9c0b-561a4b67f0a4",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_supplier_catalogs_tolerance_profile": [
   {
    "name": "0ü name shared",
    "description": "0ü description shared",
    "price_tolerance_pct": {
     "decimal": "1.5"
    },
    "price_tolerance_abs": {
     "decimal": "1.5"
    },
    "currency": "0ü ",
    "qty_tolerance_pct": {
     "decimal": "1.5"
    },
    "period_tolerance_days": 7,
    "require_gr": true,
    "is_default": true,
    "id": "1b6fd147-111e-5684-9621-c792ff831f93",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "name": "1ü name shared",
    "description": null,
    "price_tolerance_pct": {
     "decimal": "0"
    },
    "price_tolerance_abs": {
     "decimal": "0"
    },
    "currency": null,
    "qty_tolerance_pct": {
     "decimal": "0"
    },
    "period_tolerance_days": 0,
    "require_gr": false,
    "is_default": false,
    "id": "2aee509c-7c0c-5946-9d95-383d6c5363eb",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "name": "2ü name shared",
    "description": "",
    "price_tolerance_pct": {
     "decimal": "0"
    },
    "price_tolerance_abs": {
     "decimal": "0"
    },
    "currency": "",
    "qty_tolerance_pct": {
     "decimal": "0"
    },
    "period_tolerance_days": 0,
    "require_gr": true,
    "is_default": true,
    "id": "570631c7-ec10-5cc6-ac3e-c076662c97fd",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "name": "3ü name shared",
    "description": "3ü description shared",
    "price_tolerance_pct": {
     "decimal": "9999"
    },
    "price_tolerance_abs": {
     "decimal": "99999999999999"
    },
    "currency": "3ü ",
    "qty_tolerance_pct": {
     "decimal": "9999"
    },
    "period_tolerance_days": 2147483647,
    "require_gr": false,
    "is_default": false,
    "id": "8946e94d-3827-5662-a6a8-6d1f14e00259",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "name": "4ü name shared",
    "description": "4ü description shared",
    "price_tolerance_pct": {
     "decimal": "-0.01"
    },
    "price_tolerance_abs": {
     "decimal": "-0.01"
    },
    "currency": "4ü ",
    "qty_tolerance_pct": {
     "decimal": "-0.01"
    },
    "period_tolerance_days": -3,
    "require_gr": true,
    "is_default": true,
    "id": "3436287d-c9ef-5f2f-8897-2c512cda401d",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_supplier_catalogs_vendor": [
   {
    "code": "0ü code shared",
    "name": "0ü name shared",
    "legal_name": "0ü legal_name shared",
    "tax_id": "0ü tax_id shared",
    "contact_id": "0ü contact_id shared",
    "status": "active",
    "currency": "EUR",
    "payment_terms_days": 7,
    "rating": 7,
    "country_code": "0ü count",
    "region": "0ü region shared",
    "categories_json": "[]",
    "preferred_for_json": "[]",
    "contacts_json": "[]",
    "notes": "0ü notes shared",
    "tolerance_profile_name": "default",
    "id": "abfb3641-0116-59e2-baba-53c058611ecc",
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
    "legal_name": null,
    "tax_id": null,
    "contact_id": null,
    "status": "active",
    "currency": "EUR",
    "payment_terms_days": 0,
    "rating": null,
    "country_code": null,
    "region": null,
    "categories_json": "[]",
    "preferred_for_json": "[]",
    "contacts_json": "[]",
    "notes": null,
    "tolerance_profile_name": "default",
    "id": "f17ad59e-2c88-5b70-b7fd-103ac51c272c",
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
    "legal_name": "",
    "tax_id": "",
    "contact_id": "",
    "status": "active",
    "currency": "EUR",
    "payment_terms_days": 0,
    "rating": 0,
    "country_code": "",
    "region": "",
    "categories_json": "[]",
    "preferred_for_json": "[]",
    "contacts_json": "[]",
    "notes": "",
    "tolerance_profile_name": "default",
    "id": "9cd37da5-6e40-5f34-81b0-9c0906e16dab",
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
    "legal_name": "3ü legal_name shared",
    "tax_id": "3ü tax_id shared",
    "contact_id": "3ü contact_id shared",
    "status": "3ü status shared",
    "currency": "3ü currenc",
    "payment_terms_days": 2147483647,
    "rating": 2147483647,
    "country_code": "3ü count",
    "region": "3ü region shared",
    "categories_json": "[]",
    "preferred_for_json": "[]",
    "contacts_json": "[]",
    "notes": "3ü notes shared",
    "tolerance_profile_name": "3ü tolerance_profile_name shared",
    "id": "ef5da677-02df-52be-aae5-b0e180ba0f70",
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
    "legal_name": "4ü legal_name shared",
    "tax_id": "4ü tax_id shared",
    "contact_id": "4ü contact_id shared",
    "status": "4ü status shared",
    "currency": "4ü currenc",
    "payment_terms_days": -3,
    "rating": -3,
    "country_code": "4ü count",
    "region": "4ü region shared",
    "categories_json": "[]",
    "preferred_for_json": "[]",
    "contacts_json": "[]",
    "notes": "4ü notes shared",
    "tolerance_profile_name": "4ü tolerance_profile_name shared",
    "id": "2d2795c4-5230-5289-9912-93b92a378cee",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_supplier_catalogs_price_list": [
   {
    "vendor_id": "abfb3641-0116-59e2-baba-53c058611ecc",
    "name": "0ü name shared",
    "valid_from": "0ü valid_from shared",
    "valid_to": "0ü valid_to shared",
    "currency": "EUR",
    "status": "draft",
    "uploaded_by": "0ü uploaded_by shared",
    "id": "009e9fd4-5e24-58f4-81cf-3e3b37fe68e0",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "vendor_id": "f17ad59e-2c88-5b70-b7fd-103ac51c272c",
    "name": "1ü name shared",
    "valid_from": null,
    "valid_to": null,
    "currency": "EUR",
    "status": "draft",
    "uploaded_by": null,
    "id": "e0e0426c-9f84-5a2c-b49e-d76e0025e94d",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "vendor_id": "9cd37da5-6e40-5f34-81b0-9c0906e16dab",
    "name": "2ü name shared",
    "valid_from": "",
    "valid_to": "",
    "currency": "EUR",
    "status": "draft",
    "uploaded_by": "",
    "id": "cc7f8d58-48e9-597b-ad87-2cfe19fa784b",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "vendor_id": "ef5da677-02df-52be-aae5-b0e180ba0f70",
    "name": "3ü name shared",
    "valid_from": "3ü valid_from shared",
    "valid_to": "3ü valid_to shared",
    "currency": "3ü currenc",
    "status": "3ü status shared",
    "uploaded_by": "3ü uploaded_by shared",
    "id": "c41891f9-b59d-5e3f-b6a4-cfe0bbe18bed",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "vendor_id": "2d2795c4-5230-5289-9912-93b92a378cee",
    "name": "4ü name shared",
    "valid_from": "4ü valid_from shared",
    "valid_to": "4ü valid_to shared",
    "currency": "4ü currenc",
    "status": "4ü status shared",
    "uploaded_by": "4ü uploaded_by shared",
    "id": "e9016069-d4a5-50dc-8ae1-bc837747a3d2",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_supplier_catalogs_discount_agreement": [
   {
    "vendor_id": "abfb3641-0116-59e2-baba-53c058611ecc",
    "price_list_id": "009e9fd4-5e24-58f4-81cf-3e3b37fe68e0",
    "category_id": "8c459e62-f360-58f1-8167-d9ec027073de",
    "catalog_item_id": "c81bcbc2-72c0-5930-b479-a792caa617d2",
    "name": "0ü name shared",
    "reference": "0ü reference shared",
    "discount_pct": {
     "decimal": "1.5"
    },
    "fixed_net_price": {
     "decimal": "1.5"
    },
    "valid_from": "0ü valid_from shared",
    "valid_to": "0ü valid_to shared",
    "active": true,
    "notes": "0ü notes shared",
    "id": "6ebf0db8-aaa5-51c7-862a-9142525316e6",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "vendor_id": "f17ad59e-2c88-5b70-b7fd-103ac51c272c",
    "price_list_id": null,
    "category_id": null,
    "catalog_item_id": null,
    "name": "1ü name shared",
    "reference": null,
    "discount_pct": null,
    "fixed_net_price": null,
    "valid_from": null,
    "valid_to": null,
    "active": false,
    "notes": null,
    "id": "9c451db7-71b1-5957-9349-c6d386bf7d57",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "vendor_id": "9cd37da5-6e40-5f34-81b0-9c0906e16dab",
    "price_list_id": "cc7f8d58-48e9-597b-ad87-2cfe19fa784b",
    "category_id": "d4f6dd49-5977-57c8-8bf0-eae6a8ce5868",
    "catalog_item_id": "fac525c7-addb-5bfa-9194-12be58ccbb7c",
    "name": "2ü name shared",
    "reference": "",
    "discount_pct": {
     "decimal": "0"
    },
    "fixed_net_price": {
     "decimal": "0"
    },
    "valid_from": "",
    "valid_to": "",
    "active": true,
    "notes": "",
    "id": "872af6b6-31ff-51ec-9423-66bd176efce8",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "vendor_id": "ef5da677-02df-52be-aae5-b0e180ba0f70",
    "price_list_id": "c41891f9-b59d-5e3f-b6a4-cfe0bbe18bed",
    "category_id": "6ba1c9a6-aaa4-599b-bd3d-f2f2ffcad5ae",
    "catalog_item_id": "69a77c1c-9114-5dad-9c71-96ed6e1153a6",
    "name": "3ü name shared",
    "reference": "3ü reference shared",
    "discount_pct": {
     "decimal": "999"
    },
    "fixed_net_price": {
     "decimal": "99999999999999"
    },
    "valid_from": "3ü valid_from shared",
    "valid_to": "3ü valid_to shared",
    "active": false,
    "notes": "3ü notes shared",
    "id": "76701855-54dc-5ca1-b02c-20d51dd56a39",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "vendor_id": "2d2795c4-5230-5289-9912-93b92a378cee",
    "price_list_id": "e9016069-d4a5-50dc-8ae1-bc837747a3d2",
    "category_id": "25c6fd21-ed7d-5fc5-ad7d-85ab38d9a9aa",
    "catalog_item_id": "b47ea858-7b33-5c65-b701-8582375cd74b",
    "name": "4ü name shared",
    "reference": "4ü reference shared",
    "discount_pct": {
     "decimal": "-0.01"
    },
    "fixed_net_price": {
     "decimal": "-0.01"
    },
    "valid_from": "4ü valid_from shared",
    "valid_to": "4ü valid_to shared",
    "active": true,
    "notes": "4ü notes shared",
    "id": "07d26321-9cb7-563a-ae1e-e73f9e0f7ee3",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_supplier_catalogs_kyc_document": [
   {
    "vendor_id": "abfb3641-0116-59e2-baba-53c058611ecc",
    "doc_type": "0ü doc_type shared",
    "document_number": "0ü document_number shared",
    "issued_on": {
     "day": "2026-12-01"
    },
    "expires_on": {
     "day": "2026-12-01"
    },
    "issuing_country": "0ü issui",
    "issuing_authority": "0ü issuing_authority shared",
    "file_url": "0ü file_url shared",
    "status": "active",
    "verified_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "verified_by": "0ü verified_by shared",
    "notes": "0ü notes shared",
    "id": "b79d3ef0-b17d-5726-b9a2-3b95fe82b0b7",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "vendor_id": "f17ad59e-2c88-5b70-b7fd-103ac51c272c",
    "doc_type": "1ü doc_type shared",
    "document_number": null,
    "issued_on": null,
    "expires_on": null,
    "issuing_country": null,
    "issuing_authority": null,
    "file_url": null,
    "status": "active",
    "verified_at": null,
    "verified_by": null,
    "notes": null,
    "id": "a3824bff-4778-58b8-b4c9-103a1780c0f5",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "vendor_id": "9cd37da5-6e40-5f34-81b0-9c0906e16dab",
    "doc_type": "2ü doc_type shared",
    "document_number": "",
    "issued_on": {
     "day": "2026-12-03"
    },
    "expires_on": {
     "day": "2026-12-03"
    },
    "issuing_country": "",
    "issuing_authority": "",
    "file_url": "",
    "status": "active",
    "verified_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "verified_by": "",
    "notes": "",
    "id": "506758dd-a6b8-5fd4-a3f6-91d08a3a7366",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "vendor_id": "ef5da677-02df-52be-aae5-b0e180ba0f70",
    "doc_type": "3ü doc_type shared",
    "document_number": "3ü document_number shared",
    "issued_on": {
     "day": "2026-12-04"
    },
    "expires_on": {
     "day": "2026-12-04"
    },
    "issuing_country": "3ü issui",
    "issuing_authority": "3ü issuing_authority shared",
    "file_url": "3ü file_url shared",
    "status": "3ü status shared",
    "verified_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "verified_by": "3ü verified_by shared",
    "notes": "3ü notes shared",
    "id": "3c5c95f1-5b23-5b1e-a5a3-3453380fc224",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "vendor_id": "2d2795c4-5230-5289-9912-93b92a378cee",
    "doc_type": "4ü doc_type shared",
    "document_number": "4ü document_number shared",
    "issued_on": {
     "day": "2026-12-05"
    },
    "expires_on": {
     "day": "2026-12-05"
    },
    "issuing_country": "4ü issui",
    "issuing_authority": "4ü issuing_authority shared",
    "file_url": "4ü file_url shared",
    "status": "4ü status shared",
    "verified_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "verified_by": "4ü verified_by shared",
    "notes": "4ü notes shared",
    "id": "3a55ffb5-72c8-5dbb-9881-dfcaa1ad5595",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_supplier_catalogs_scorecard": [
   {
    "vendor_id": "abfb3641-0116-59e2-baba-53c058611ecc",
    "period_start": {
     "day": "2026-12-01"
    },
    "period_end": {
     "day": "2026-12-01"
    },
    "delivery_score": {
     "decimal": "1.5"
    },
    "quality_score": {
     "decimal": "1.5"
    },
    "price_score": {
     "decimal": "1.5"
    },
    "esg_score": {
     "decimal": "1.5"
    },
    "composite_score": {
     "decimal": "1.5"
    },
    "inputs_json": "{}",
    "weights_json": "{}",
    "computed_at": {
     "moment": "2026-12-01T23:00:00+00:00"
    },
    "id": "6d0e8a04-b76c-5c31-bf18-764d97cec646",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "vendor_id": "f17ad59e-2c88-5b70-b7fd-103ac51c272c",
    "period_start": {
     "day": "2026-12-02"
    },
    "period_end": {
     "day": "2026-12-02"
    },
    "delivery_score": {
     "decimal": "0"
    },
    "quality_score": {
     "decimal": "0"
    },
    "price_score": {
     "decimal": "0"
    },
    "esg_score": {
     "decimal": "0"
    },
    "composite_score": {
     "decimal": "0"
    },
    "inputs_json": "{}",
    "weights_json": "{}",
    "computed_at": {
     "moment": "2026-12-02T23:00:00+00:00"
    },
    "id": "1cdda1b2-7fe1-5121-9f96-67643834aa34",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "vendor_id": "9cd37da5-6e40-5f34-81b0-9c0906e16dab",
    "period_start": {
     "day": "2026-12-03"
    },
    "period_end": {
     "day": "2026-12-03"
    },
    "delivery_score": {
     "decimal": "0"
    },
    "quality_score": {
     "decimal": "0"
    },
    "price_score": {
     "decimal": "0"
    },
    "esg_score": {
     "decimal": "0"
    },
    "composite_score": {
     "decimal": "0"
    },
    "inputs_json": "{}",
    "weights_json": "{}",
    "computed_at": {
     "moment": "2026-12-03T23:00:00+00:00"
    },
    "id": "5ab2caba-6eb6-5933-9da4-b5968be3a5cd",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "vendor_id": "ef5da677-02df-52be-aae5-b0e180ba0f70",
    "period_start": {
     "day": "2026-12-04"
    },
    "period_end": {
     "day": "2026-12-04"
    },
    "delivery_score": {
     "decimal": "9999"
    },
    "quality_score": {
     "decimal": "9999"
    },
    "price_score": {
     "decimal": "9999"
    },
    "esg_score": {
     "decimal": "9999"
    },
    "composite_score": {
     "decimal": "9999"
    },
    "inputs_json": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "weights_json": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "computed_at": {
     "moment": "2026-12-04T23:00:00+00:00"
    },
    "id": "56aeb615-a339-5639-9a00-ba5fcc905ae4",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "vendor_id": "2d2795c4-5230-5289-9912-93b92a378cee",
    "period_start": {
     "day": "2026-12-05"
    },
    "period_end": {
     "day": "2026-12-05"
    },
    "delivery_score": {
     "decimal": "-0.01"
    },
    "quality_score": {
     "decimal": "-0.01"
    },
    "price_score": {
     "decimal": "-0.01"
    },
    "esg_score": {
     "decimal": "-0.01"
    },
    "composite_score": {
     "decimal": "-0.01"
    },
    "inputs_json": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "weights_json": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "computed_at": {
     "moment": "2026-12-05T23:00:00+00:00"
    },
    "id": "8def507f-5fd0-5049-af69-5ede92884349",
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
   "name": "list_item_attachments: row 0",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: row 1",
   "path": "/api/v1/supplier-catalogs/catalog-items/03fcd6b5-8246-5010-9054-7988c735d42f/attachments",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: row 2",
   "path": "/api/v1/supplier-catalogs/catalog-items/072fa289-b3d3-5155-807a-35f8deefc996/attachments",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: row 3",
   "path": "/api/v1/supplier-catalogs/catalog-items/728b01b8-8968-5080-8f11-326e79e41368/attachments",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: row 4",
   "path": "/api/v1/supplier-catalogs/catalog-items/e72ccd23-1475-529d-b878-9e27aa91e29a/attachments",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: a row of a foreign project",
   "path": "/api/v1/supplier-catalogs/catalog-items/8637a4f5-0b28-521e-92d1-cbbda77fc35a/attachments",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_item_attachments: an unknown id",
   "path": "/api/v1/supplier-catalogs/catalog-items/b30dd24f-1e78-5681-9023-9effd6a4f44e/attachments",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_item_attachments: no id",
   "path": "/api/v1/supplier-catalogs/catalog-items/nothing/attachments",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_item_attachments: offset = 0",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: offset = 2",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: offset = 1000",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: bad offset='-1'",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_item_attachments: bad offset='x'",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_item_attachments: bad offset='1.5'",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_item_attachments: bad offset=''",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_item_attachments: limit = 1",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: limit = 2",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: limit = 1000",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?limit=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: bad limit='0'",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_item_attachments: bad limit='1001'",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?limit=1001",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_item_attachments: bad limit='x'",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_item_attachments: bad limit='1.5'",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_item_attachments: bad limit=''",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_item_attachments: second page of one",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: behind the last page",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_item_attachments: an unknown parameter",
   "path": "/api/v1/supplier-catalogs/catalog-items/5354fffa-879d-5f99-b3a9-007662d30ec7/attachments?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_categories: all rows",
   "path": "/api/v1/supplier-catalogs/categories",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_categories: an unknown parameter",
   "path": "/api/v1/supplier-catalogs/categories?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: all rows",
   "path": "/api/v1/supplier-catalogs/commodity-codes",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: scheme = 'unspsc'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?scheme=unspsc",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: scheme = 'ü'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?scheme=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: scheme = 'no such text'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?scheme=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: scheme = '%'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?scheme=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: scheme = ''",
   "path": "/api/v1/supplier-catalogs/commodity-codes?scheme=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: search = 'ü'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?search=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: search = 'no such text'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?search=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: search = '%'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?search=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: search = ''",
   "path": "/api/v1/supplier-catalogs/commodity-codes?search=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: bad search='xxxxxxxxxxxxxxxxxxxx'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?search=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: parent_code = '0ü parent_code shared'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?parent_code=0%C3%BC%20parent_code%20shared",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: parent_code = 'ü'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?parent_code=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: parent_code = 'no such text'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?parent_code=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: parent_code = '%'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?parent_code=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: parent_code = ''",
   "path": "/api/v1/supplier-catalogs/commodity-codes?parent_code=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: bad parent_code='xxxxxxxxxxxxxxxxxxxx'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?parent_code=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: level = 1",
   "path": "/api/v1/supplier-catalogs/commodity-codes?level=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: level = 2",
   "path": "/api/v1/supplier-catalogs/commodity-codes?level=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: level = 10",
   "path": "/api/v1/supplier-catalogs/commodity-codes?level=10",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: bad level='0'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?level=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: bad level='11'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?level=11",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: bad level='x'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?level=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: bad level='1.5'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?level=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: bad level=''",
   "path": "/api/v1/supplier-catalogs/commodity-codes?level=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: offset = 0",
   "path": "/api/v1/supplier-catalogs/commodity-codes?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: offset = 2",
   "path": "/api/v1/supplier-catalogs/commodity-codes?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: offset = 1000",
   "path": "/api/v1/supplier-catalogs/commodity-codes?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: bad offset='-1'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: bad offset='x'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: bad offset='1.5'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: bad offset=''",
   "path": "/api/v1/supplier-catalogs/commodity-codes?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: limit = 1",
   "path": "/api/v1/supplier-catalogs/commodity-codes?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: limit = 2",
   "path": "/api/v1/supplier-catalogs/commodity-codes?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: limit = 1000",
   "path": "/api/v1/supplier-catalogs/commodity-codes?limit=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: bad limit='0'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: bad limit='1001'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?limit=1001",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: bad limit='x'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: bad limit='1.5'",
   "path": "/api/v1/supplier-catalogs/commodity-codes?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: bad limit=''",
   "path": "/api/v1/supplier-catalogs/commodity-codes?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_commodity_codes: second page of one",
   "path": "/api/v1/supplier-catalogs/commodity-codes?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: behind the last page",
   "path": "/api/v1/supplier-catalogs/commodity-codes?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_commodity_codes: an unknown parameter",
   "path": "/api/v1/supplier-catalogs/commodity-codes?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_tolerance_profiles: all rows",
   "path": "/api/v1/supplier-catalogs/tolerance-profiles",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_tolerance_profiles: an unknown parameter",
   "path": "/api/v1/supplier-catalogs/tolerance-profiles?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: all rows",
   "path": "/api/v1/supplier-catalogs/vendors",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: status = 'active'",
   "path": "/api/v1/supplier-catalogs/vendors?status=active",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: status = 'ü'",
   "path": "/api/v1/supplier-catalogs/vendors?status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: status = 'no such text'",
   "path": "/api/v1/supplier-catalogs/vendors?status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: status = '%'",
   "path": "/api/v1/supplier-catalogs/vendors?status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: status = ''",
   "path": "/api/v1/supplier-catalogs/vendors?status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: country_code = '0ü count'",
   "path": "/api/v1/supplier-catalogs/vendors?country_code=0%C3%BC%20count",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: country_code = 'ü'",
   "path": "/api/v1/supplier-catalogs/vendors?country_code=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: country_code = 'no such text'",
   "path": "/api/v1/supplier-catalogs/vendors?country_code=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: country_code = '%'",
   "path": "/api/v1/supplier-catalogs/vendors?country_code=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: country_code = ''",
   "path": "/api/v1/supplier-catalogs/vendors?country_code=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: offset = 0",
   "path": "/api/v1/supplier-catalogs/vendors?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: offset = 2",
   "path": "/api/v1/supplier-catalogs/vendors?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: offset = 1000",
   "path": "/api/v1/supplier-catalogs/vendors?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: bad offset='-1'",
   "path": "/api/v1/supplier-catalogs/vendors?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendors: bad offset='x'",
   "path": "/api/v1/supplier-catalogs/vendors?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendors: bad offset='1.5'",
   "path": "/api/v1/supplier-catalogs/vendors?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendors: bad offset=''",
   "path": "/api/v1/supplier-catalogs/vendors?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendors: limit = 1",
   "path": "/api/v1/supplier-catalogs/vendors?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: limit = 2",
   "path": "/api/v1/supplier-catalogs/vendors?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: limit = 200",
   "path": "/api/v1/supplier-catalogs/vendors?limit=200",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: bad limit='0'",
   "path": "/api/v1/supplier-catalogs/vendors?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendors: bad limit='201'",
   "path": "/api/v1/supplier-catalogs/vendors?limit=201",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendors: bad limit='x'",
   "path": "/api/v1/supplier-catalogs/vendors?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendors: bad limit='1.5'",
   "path": "/api/v1/supplier-catalogs/vendors?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendors: bad limit=''",
   "path": "/api/v1/supplier-catalogs/vendors?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendors: second page of one",
   "path": "/api/v1/supplier-catalogs/vendors?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: behind the last page",
   "path": "/api/v1/supplier-catalogs/vendors?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendors: an unknown parameter",
   "path": "/api/v1/supplier-catalogs/vendors?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_vendor: row 0",
   "path": "/api/v1/supplier-catalogs/vendors/abfb3641-0116-59e2-baba-53c058611ecc",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_vendor: row 1",
   "path": "/api/v1/supplier-catalogs/vendors/f17ad59e-2c88-5b70-b7fd-103ac51c272c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_vendor: row 2",
   "path": "/api/v1/supplier-catalogs/vendors/9cd37da5-6e40-5f34-81b0-9c0906e16dab",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_vendor: row 3",
   "path": "/api/v1/supplier-catalogs/vendors/ef5da677-02df-52be-aae5-b0e180ba0f70",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_vendor: row 4",
   "path": "/api/v1/supplier-catalogs/vendors/2d2795c4-5230-5289-9912-93b92a378cee",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_vendor: an unknown id",
   "path": "/api/v1/supplier-catalogs/vendors/ca6274a6-167a-5295-9469-ea6769f7ca66",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_vendor: no id",
   "path": "/api/v1/supplier-catalogs/vendors/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_vendor: an unknown parameter",
   "path": "/api/v1/supplier-catalogs/vendors/abfb3641-0116-59e2-baba-53c058611ecc?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: row 0",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: row 1",
   "path": "/api/v1/supplier-catalogs/vendors/9c451db7-71b1-5957-9349-c6d386bf7d57/discounts",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: row 2",
   "path": "/api/v1/supplier-catalogs/vendors/872af6b6-31ff-51ec-9423-66bd176efce8/discounts",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: row 3",
   "path": "/api/v1/supplier-catalogs/vendors/76701855-54dc-5ca1-b02c-20d51dd56a39/discounts",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: row 4",
   "path": "/api/v1/supplier-catalogs/vendors/07d26321-9cb7-563a-ae1e-e73f9e0f7ee3/discounts",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: an unknown id",
   "path": "/api/v1/supplier-catalogs/vendors/fb986012-0770-56ba-bcd6-adc64d4811b2/discounts",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_vendor_discounts: no id",
   "path": "/api/v1/supplier-catalogs/vendors/nothing/discounts",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_vendor_discounts: offset = 0",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: offset = 2",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: offset = 1000",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: bad offset='-1'",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_discounts: bad offset='x'",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_discounts: bad offset='1.5'",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_discounts: bad offset=''",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_discounts: limit = 1",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: limit = 2",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: limit = 1000",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?limit=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: bad limit='0'",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_discounts: bad limit='1001'",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?limit=1001",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_discounts: bad limit='x'",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_discounts: bad limit='1.5'",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_discounts: bad limit=''",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_discounts: second page of one",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: behind the last page",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_discounts: an unknown parameter",
   "path": "/api/v1/supplier-catalogs/vendors/6ebf0db8-aaa5-51c7-862a-9142525316e6/discounts?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_kyc: row 0",
   "path": "/api/v1/supplier-catalogs/vendors/b79d3ef0-b17d-5726-b9a2-3b95fe82b0b7/kyc",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_kyc: row 1",
   "path": "/api/v1/supplier-catalogs/vendors/a3824bff-4778-58b8-b4c9-103a1780c0f5/kyc",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_kyc: row 2",
   "path": "/api/v1/supplier-catalogs/vendors/506758dd-a6b8-5fd4-a3f6-91d08a3a7366/kyc",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_kyc: row 3",
   "path": "/api/v1/supplier-catalogs/vendors/3c5c95f1-5b23-5b1e-a5a3-3453380fc224/kyc",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_kyc: row 4",
   "path": "/api/v1/supplier-catalogs/vendors/3a55ffb5-72c8-5dbb-9881-dfcaa1ad5595/kyc",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_kyc: an unknown id",
   "path": "/api/v1/supplier-catalogs/vendors/b398383d-1a25-5e6c-b1e2-a4abac5d449c/kyc",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_vendor_kyc: no id",
   "path": "/api/v1/supplier-catalogs/vendors/nothing/kyc",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_vendor_kyc: an unknown parameter",
   "path": "/api/v1/supplier-catalogs/vendors/b79d3ef0-b17d-5726-b9a2-3b95fe82b0b7/kyc?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_scorecards: row 0",
   "path": "/api/v1/supplier-catalogs/vendors/6d0e8a04-b76c-5c31-bf18-764d97cec646/scorecards",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_scorecards: row 1",
   "path": "/api/v1/supplier-catalogs/vendors/1cdda1b2-7fe1-5121-9f96-67643834aa34/scorecards",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_scorecards: row 2",
   "path": "/api/v1/supplier-catalogs/vendors/5ab2caba-6eb6-5933-9da4-b5968be3a5cd/scorecards",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_scorecards: row 3",
   "path": "/api/v1/supplier-catalogs/vendors/56aeb615-a339-5639-9a00-ba5fcc905ae4/scorecards",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_scorecards: row 4",
   "path": "/api/v1/supplier-catalogs/vendors/8def507f-5fd0-5049-af69-5ede92884349/scorecards",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_scorecards: an unknown id",
   "path": "/api/v1/supplier-catalogs/vendors/289117ed-fd0d-5076-b054-1c4b6ede9c64/scorecards",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_vendor_scorecards: no id",
   "path": "/api/v1/supplier-catalogs/vendors/nothing/scorecards",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_vendor_scorecards: limit = 1",
   "path": "/api/v1/supplier-catalogs/vendors/6d0e8a04-b76c-5c31-bf18-764d97cec646/scorecards?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_scorecards: limit = 2",
   "path": "/api/v1/supplier-catalogs/vendors/6d0e8a04-b76c-5c31-bf18-764d97cec646/scorecards?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_scorecards: limit = 120",
   "path": "/api/v1/supplier-catalogs/vendors/6d0e8a04-b76c-5c31-bf18-764d97cec646/scorecards?limit=120",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_vendor_scorecards: bad limit='0'",
   "path": "/api/v1/supplier-catalogs/vendors/6d0e8a04-b76c-5c31-bf18-764d97cec646/scorecards?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_scorecards: bad limit='121'",
   "path": "/api/v1/supplier-catalogs/vendors/6d0e8a04-b76c-5c31-bf18-764d97cec646/scorecards?limit=121",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_scorecards: bad limit='x'",
   "path": "/api/v1/supplier-catalogs/vendors/6d0e8a04-b76c-5c31-bf18-764d97cec646/scorecards?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_scorecards: bad limit='1.5'",
   "path": "/api/v1/supplier-catalogs/vendors/6d0e8a04-b76c-5c31-bf18-764d97cec646/scorecards?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_scorecards: bad limit=''",
   "path": "/api/v1/supplier-catalogs/vendors/6d0e8a04-b76c-5c31-bf18-764d97cec646/scorecards?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_vendor_scorecards: an unknown parameter",
   "path": "/api/v1/supplier-catalogs/vendors/6d0e8a04-b76c-5c31-bf18-764d97cec646/scorecards?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
