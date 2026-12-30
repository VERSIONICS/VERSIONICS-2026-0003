# PDMGuard 1.13.0 · revision r18

**Software archive** · VERSIONICS-2026-0003 · **Research candidate**

Shuokai Wang and Bo Zeng · [MIT license](LICENSE) · [Download this release](https://github.com/VERSIONICS/VERSIONICS-2026-0003/releases/tag/v1.13.0-r18) · [Catalog entry](https://versionics.github.io/Software-Catalog/?id=VERSIONICS-2026-0003)

PDMGuard checks whether structured claims about equipment match the sensor evidence provided for each asset. It records how a maintenance policy handles those claims and saves the evidence needed to replay the decisions.

## Try a complete run

Download the wheel and `fleet-seed7.json` from this release. In a fresh Python 3.10+ virtual environment, run these commands from their download directory. The default workflow uses the Python standard library and a deterministic template adapter.

```shell
python -m pip install --no-index --no-deps pdmguard-1.13.0-1versionicsr18-py3-none-any.whl
pdmguard --version
pdmguard run fleet-seed7.json --pipeline P4V2 --narrative-seed 0 -o report
pdmguard verify-run report
```

Use a new or empty output directory each time. To recreate the input, run `pdmguard generate --fleet-seed 7 -o regenerated.json`. The sample covers 120 synthetic assets. A successful replay reports `valid` as true, `n_records` as 120 and `reconstruction` as `exact`.

- Open `report/decisions.csv` to inspect one decision per asset.
- Use `report/audit.jsonl` to trace a decision back to its evidence.
- Check `report/run_manifest.json` for the model settings and source identity.

Replay checks internal consistency. It cannot establish the accuracy of a sensor, the origin of a file or the safety of a real maintenance action. These synthetic examples do not validate a deployment on industrial equipment.

## Work from source

From the extracted directory containing `pyproject.toml`, run the following commands.

```shell
python -m unittest discover -s pdmguard/tests
python -m pdmguard.cli --version
python -m pdmguard.cli examples --extract local-examples
```

The example scripts ship under `pdmguard/examples/`. Matplotlib 3.10.8 is optional for figures. See the [model specification](docs/model.md), [adapter documentation](docs/adapters.md), [migration notes](docs/migration.md) and [archive checks](CHECKS.md).

## Version and citation

Wang, Shuokai and Zeng, Bo (2026). *PDMGuard* (1.13.0, revision r18). VERSIONICS. [Tagged release](https://github.com/VERSIONICS/VERSIONICS-2026-0003/releases/tag/v1.13.0-r18).

The release tag is `v1.13.0-r18`. The Python package reports `1.13.0`. The VERSIONICS wheel uses build tag `1versionicsr18`. A historical module description still mentions 1.9. The version variable, package metadata and command line identify this version as 1.13.0. VERSIONICS retained the original Python files to preserve source identity. The original copyright notice is in [LICENSE](LICENSE).
