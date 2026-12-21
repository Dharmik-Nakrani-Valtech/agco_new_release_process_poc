"""EDH-123: customer contract job (DEMO entry point run by the Databricks job).

Each feature has its own folder and its own job resource, so reverting the feature
removes exactly this code and this job.
"""
import json
import pathlib
import sys

FEATURE = "EDH-123"


def feature_enabled(env: str) -> bool:
    """Runtime flag (rollback level 4): switch the feature off without a deployment."""
    cfg_path = pathlib.Path(__file__).resolve().parents[2] / "config" / f"{env}.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    return bool(cfg.get("feature_flags", {}).get(FEATURE, False))


def main(env: str) -> None:
    if not feature_enabled(env):
        print(f"{FEATURE} disabled by feature flag in {env}; nothing to do")
        return
    from pyspark.sql import SparkSession  # available on Databricks clusters

    spark = SparkSession.builder.getOrCreate()
    catalog = json.loads((pathlib.Path(__file__).resolve().parents[2] / "config" / f"{env}.json")
                         .read_text(encoding="utf-8"))["catalog"]
    spark.sql(f"CREATE TABLE IF NOT EXISTS {catalog}.edh.customer_contract "
              "(customer_id STRING, contract_start DATE, is_active BOOLEAN)")
    print(f"{FEATURE} ran in {env}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "edh-test")
