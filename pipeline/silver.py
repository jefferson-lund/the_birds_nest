"""
Cleaning new bronze observations and overwriting affected silver partitions
"""

import utils
import silver_utils

def main():
    fs = utils.get_fs()
    records = silver_utils.read_new_records(fs)
    frame = silver_utils.clean_records(records)
    frame = silver_utils.add_derived_columns(frame)
    frame = silver_utils.deduplicate_records(frame)
    silver_utils.write_partitions(fs, frame)
    silver_utils.advance_watermark(fs, frame)

if __name__ == "__main__":
    utils.run(main, "silver")