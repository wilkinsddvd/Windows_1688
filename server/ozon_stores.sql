CREATE TABLE IF NOT EXISTS ozon_stores (
  owner VARCHAR(191) COLLATE utf8mb4_bin NOT NULL,
  client_id VARCHAR(24) CHARACTER SET ascii NOT NULL,
  name VARCHAR(100) NOT NULL,
  secret VARBINARY(2048) NOT NULL,
  expires_on DATE NULL,
  checked_at DATETIME NOT NULL,
  api_status VARCHAR(16) NOT NULL,
  PRIMARY KEY (owner, client_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS ozon_import_tasks (
  owner VARCHAR(191) COLLATE utf8mb4_bin NOT NULL,
  client_id VARCHAR(24) CHARACTER SET ascii NOT NULL,
  offer_id VARCHAR(50) COLLATE utf8mb4_bin NOT NULL,
  task_id VARCHAR(24) CHARACTER SET ascii NULL,
  state VARCHAR(24) NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (owner, client_id, offer_id),
  UNIQUE KEY ozon_task_lookup (owner, client_id, task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS ozon_publish_preferences (
  owner VARCHAR(191) COLLATE utf8mb4_bin NOT NULL,
  client_id VARCHAR(24) CHARACTER SET ascii NOT NULL,
  currency VARCHAR(3) NOT NULL,
  vat VARCHAR(8) NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (owner,client_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS ozon_product_drafts (
  owner VARCHAR(191) COLLATE utf8mb4_bin NOT NULL,
  client_id VARCHAR(24) CHARACTER SET ascii NOT NULL,
  source VARCHAR(32) CHARACTER SET ascii NOT NULL,
  payload JSON NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (owner,client_id,source)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
