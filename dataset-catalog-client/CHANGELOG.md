# Changelog

## Unreleased

- S3 folder checksums now discover a prefix once and resolve each object
  concurrently. A folder operation issues **one** `ListObjectsV2` pagination
  pass instead of two, and no longer HEADs every child before fetching any:
  a worker can download one object while another object's `HeadObject` is
  still in flight. That removed barrier is what shortens wall clock on folders
  where only some children carry a stored checksum. The number of `HeadObject`
  calls is otherwise unchanged — a listing carries no digest values, so every
  object whose selected algorithm might be reusable is still HEADed. The
  exception is objects whose listing explicitly reports a different checksum
  algorithm (or none at all), which are no longer HEADed.
- **Behaviour change.** Automatic algorithm selection (`algorithm=None`) for an
  S3 folder now ranks only the S3-native algorithms the listing reports, so it
  no longer discovers metadata-backed algorithms such as `blake3` before
  choosing. A folder that previously auto-selected `blake3` from
  `x-checksum-blake3` metadata may now select a native algorithm and produce a
  different folder digest. Pass `algorithm=` explicitly to pin the choice.
  Previously registered assets are not stranded: the algorithm is recorded
  alongside the value in `checksum_alg`, so re-verifying an existing asset with
  its recorded algorithm still reproduces its stored digest. What changed is
  which algorithm a *new* automatic run picks, not the reproducibility of old
  values.
- Distinguish directory children in folder checksums by appending `/` to their
  names in the hash input. Folders containing subdirectories receive new hashes;
  algorithm labels, file hashes, and existing checksummed assets remain unchanged.
  Recompute older nested-folder checksums before comparing them with new values.

## [1.8.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v1.7.0...catalog-client-v1.8.0) (2026-12-22)


### Features

* **client:** catch the catalog CLI up with the prod read API ([#116](https://github.com/chanzuckerberg/dataset-catalog/issues/116)) ([40e8212](https://github.com/chanzuckerberg/dataset-catalog/commit/40e8212a95acc5c7819ddf6c7390e66cf039c961))
* **client:** fields param on datasets.resolve to fetch only some sections ([#118](https://github.com/chanzuckerberg/dataset-catalog/issues/118)) ([f0d0096](https://github.com/chanzuckerberg/dataset-catalog/commit/f0d0096d7f69c866ca7423b02ea77618a972337f))

## [1.7.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v1.6.0...catalog-client-v1.7.0) (2026-12-09)


### Features

* **client:** support mirror copies, dataset instances and shape=v2 ([#102](https://github.com/chanzuckerberg/dataset-catalog/issues/102)) ([a643c04](https://github.com/chanzuckerberg/dataset-catalog/commit/a643c0473254a4301f2bd44757861795a6559904))


### Miscellaneous

* **deps:** bump certifi in /dataset-catalog-client ([#91](https://github.com/chanzuckerberg/dataset-catalog/issues/91)) ([ccd1d3c](https://github.com/chanzuckerberg/dataset-catalog/commit/ccd1d3ca0f080d983d8aaa95e480b9a9b2422e94))
* **deps:** bump filelock in /dataset-catalog-client ([#113](https://github.com/chanzuckerberg/dataset-catalog/issues/113)) ([f522658](https://github.com/chanzuckerberg/dataset-catalog/commit/f5226584cfc06d6db1a16f37fa3aa16dc5f934ce))
* **deps:** bump tornado from 6.5.5 to 6.6.1 in /dataset-catalog-client ([#99](https://github.com/chanzuckerberg/dataset-catalog/issues/99)) ([7e46bf4](https://github.com/chanzuckerberg/dataset-catalog/commit/7e46bf4d85b1fb7896d73ee270281918e852f2ea))

## [1.6.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v1.5.0...catalog-client-v1.6.0) (2026-11-18)


### Features

* **client:** add single_nucleus observation unit and adopt schema v1.8.1 ([#109](https://github.com/chanzuckerberg/dataset-catalog/issues/109)) ([0de5e98](https://github.com/chanzuckerberg/dataset-catalog/commit/0de5e98c5091b56db52ca18dbfb2cea6609d3ee0))

## [1.5.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v1.4.0...catalog-client-v1.5.0) (2026-11-17)


### Features

* **client:** add registration runtime for pipelines ([#105](https://github.com/chanzuckerberg/dataset-catalog/issues/105)) ([60dccca](https://github.com/chanzuckerberg/dataset-catalog/commit/60dccca41dfc810abba95a3c7602f5e8f6cad7aa))
* **plugin:** rebuild catalog plugin around onboarding design ([#106](https://github.com/chanzuckerberg/dataset-catalog/issues/106)) ([34fbe5b](https://github.com/chanzuckerberg/dataset-catalog/commit/34fbe5b0826538d36236bd4cd40b6a172a152764))

## [1.4.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v1.3.0...catalog-client-v1.4.0) (2026-11-16)


### Features

* let the client register and promote draft datasets ([#103](https://github.com/chanzuckerberg/dataset-catalog/issues/103)) ([7960c22](https://github.com/chanzuckerberg/dataset-catalog/commit/7960c223a558c252f23496480b660c1fce655e02))

## [1.3.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v1.2.0...catalog-client-v1.3.0) (2026-11-14)


### Features

* adopt dataset schema v1.8.0 and /api/v1/ routes in client ([#100](https://github.com/chanzuckerberg/dataset-catalog/issues/100)) ([297b93c](https://github.com/chanzuckerberg/dataset-catalog/commit/297b93c291d6e42ff8e667625044d565f3496050))

## [1.2.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v1.1.0...catalog-client-v1.2.0) (2026-11-02)


### Features

* adopt dataset schema v1.7.0 in schema docs and client ([#95](https://github.com/chanzuckerberg/dataset-catalog/issues/95)) ([1512f42](https://github.com/chanzuckerberg/dataset-catalog/commit/1512f42aac43c549acd1f5e2bca87f2af8edae27))

## [1.1.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v1.0.0...catalog-client-v1.1.0) (2026-10-22)


### Features

* adopt dataset schema v1.6.0 in schema docs, client, and plugin ([#89](https://github.com/chanzuckerberg/dataset-catalog/issues/89)) ([1bdd22f](https://github.com/chanzuckerberg/dataset-catalog/commit/1bdd22f5df34922b620d54035c710979f10aa221))

## [1.0.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v0.7.0...catalog-client-v1.0.0) (2026-09-21)


### ⚠ BREAKING CHANGES

* **client:** `datasets.search()` no longer accepts `offset` — page with `cursor` or use `iter_search()`. `datasets.list()` returns `CursorPaginatedResponse` rather than `PaginatedResponse`, whose `total` and `offset` are now optional. `DatasetSearchResponse.offset` is gone. The `catalog search --offset` flag is replaced by `--cursor`.

### Features

* adopt dataset schema v1.5.0 in schema docs, client, and plugin ([#81](https://github.com/chanzuckerberg/dataset-catalog/issues/81)) ([27362d1](https://github.com/chanzuckerberg/dataset-catalog/commit/27362d168b3c9899e0e58ea3fb0c56f4c30f3a27))
* **checksum:** resolve S3 folders in one pass with split worker budgets ([#84](https://github.com/chanzuckerberg/dataset-catalog/issues/84)) ([f6cab46](https://github.com/chanzuckerberg/dataset-catalog/commit/f6cab46683eac136406195600848b08536d2f072))
* **client:** cursor pagination for dataset list and search ([#75](https://github.com/chanzuckerberg/dataset-catalog/issues/75)) ([7abef97](https://github.com/chanzuckerberg/dataset-catalog/commit/7abef9791546b40d03e0a317f865618a0de73225))

## [0.7.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v0.6.0...catalog-client-v0.7.0) (2026-08-17)


### Features

* **checksum:** parallel folder hashing and a checksum CLI subcommand ([#69](https://github.com/chanzuckerberg/dataset-catalog/issues/69)) ([f29bc78](https://github.com/chanzuckerberg/dataset-catalog/commit/f29bc7811bb8366a84cdd7198206493a8d80ae84))

## [0.6.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v0.5.1...catalog-client-v0.6.0) (2026-08-14)


### Features

* Improving checksum generation robustness and usability ([#18](https://github.com/chanzuckerberg/dataset-catalog/issues/18)) ([0635c53](https://github.com/chanzuckerberg/dataset-catalog/commit/0635c5379c52b8ee8747052bfcce557b00f10a59))
* support Python 3.11 ([#65](https://github.com/chanzuckerberg/dataset-catalog/issues/65)) ([faebc4f](https://github.com/chanzuckerberg/dataset-catalog/commit/faebc4fac198dc026efaeb331e9e3560be8d369a))

## [0.5.1](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v0.5.0...catalog-client-v0.5.1) (2026-07-23)


### Miscellaneous

* **deps:** bump cryptography in /dataset-catalog-client ([#43](https://github.com/chanzuckerberg/dataset-catalog/issues/43)) ([fdb3766](https://github.com/chanzuckerberg/dataset-catalog/commit/fdb37662a7ccbae27ab89efce404667898a97e2b))

## [0.5.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v0.4.0...catalog-client-v0.5.0) (2026-07-15)


### Features

* no-install REST read path, OLS expansion, and catalog-reader subagent ([#56](https://github.com/chanzuckerberg/dataset-catalog/issues/56)) ([4348b19](https://github.com/chanzuckerberg/dataset-catalog/commit/4348b19945931bd889dff91421954d11c0af17e3))

## [0.4.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v0.3.0...catalog-client-v0.4.0) (2026-07-14)


### Features

* **client:** add read-only catalog-client CLI ([#55](https://github.com/chanzuckerberg/dataset-catalog/issues/55)) ([e6db799](https://github.com/chanzuckerberg/dataset-catalog/commit/e6db799f897470629a050450093f935165bde967))


### Miscellaneous

* **deps:** bump jupyter-server in /dataset-catalog-client ([#44](https://github.com/chanzuckerberg/dataset-catalog/issues/44)) ([6b64085](https://github.com/chanzuckerberg/dataset-catalog/commit/6b64085b1f57a53535b520c98822b5bb2851ebf1))
* **deps:** bump mistune from 3.2.1 to 3.3.0 in /dataset-catalog-client ([#54](https://github.com/chanzuckerberg/dataset-catalog/issues/54)) ([116b163](https://github.com/chanzuckerberg/dataset-catalog/commit/116b1635ae21cfeb6c0863c0e8649b062d2dbac4))
* **deps:** bump urllib3 from 2.6.3 to 2.7.0 in /dataset-catalog-client ([#34](https://github.com/chanzuckerberg/dataset-catalog/issues/34)) ([81524d7](https://github.com/chanzuckerberg/dataset-catalog/commit/81524d723945795ec78dda59de13b071fffbb36c))

## [0.3.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v0.2.0...catalog-client-v0.3.0) (2026-06-16)


### Features

* Adding collection entries endpoint ([#36](https://github.com/chanzuckerberg/dataset-catalog/issues/36)) ([ae2e604](https://github.com/chanzuckerberg/dataset-catalog/commit/ae2e604fa18eee6cd9b01f183d3cd47a2ed4c5e6))
* Generate manifest from collections ([#38](https://github.com/chanzuckerberg/dataset-catalog/issues/38)) ([bd3854a](https://github.com/chanzuckerberg/dataset-catalog/commit/bd3854a60243db09271f6a56a19c55cbb9100955))
* sync client with catalog-api ([#26](https://github.com/chanzuckerberg/dataset-catalog/issues/26)) ([e980c91](https://github.com/chanzuckerberg/dataset-catalog/commit/e980c91fdf4e6e096816fbdc57da302c9cfb958d))


### Bug Fixes

* Updating the collection client to be in sync with API ([#32](https://github.com/chanzuckerberg/dataset-catalog/issues/32)) ([2958d84](https://github.com/chanzuckerberg/dataset-catalog/commit/2958d84acef5a11d082d4e899d50786110f30a3e))


### Miscellaneous

* Align catalog client with API ([#40](https://github.com/chanzuckerberg/dataset-catalog/issues/40)) ([2d74fab](https://github.com/chanzuckerberg/dataset-catalog/commit/2d74fab79f50cc515b31285e2ee212cb71e8ce19))
* **deps:** bump jupyter-server in /dataset-catalog-client ([#29](https://github.com/chanzuckerberg/dataset-catalog/issues/29)) ([1dca485](https://github.com/chanzuckerberg/dataset-catalog/commit/1dca48528d0b755b380f6ab14ed33dae333dcf73))
* **deps:** bump mistune from 3.2.0 to 3.2.1 in /dataset-catalog-client ([#30](https://github.com/chanzuckerberg/dataset-catalog/issues/30)) ([93a6f7b](https://github.com/chanzuckerberg/dataset-catalog/commit/93a6f7b724611983211e190143b1c761341d148d))
* Making registration methods consistent ([#35](https://github.com/chanzuckerberg/dataset-catalog/issues/35)) ([7a99285](https://github.com/chanzuckerberg/dataset-catalog/commit/7a99285317f0157d7c7fc2085316354c7d741868))

## [0.2.0](https://github.com/chanzuckerberg/dataset-catalog/compare/catalog-client-v0.1.0...catalog-client-v0.2.0) (2026-05-01)


### Features

* add _SyncBase/_AsyncBase; remove old base.py ([9c80f84](https://github.com/chanzuckerberg/dataset-catalog/commit/9c80f844d2f59dcaccb12f7361e642cc4e07c778))
* add CatalogClient, AsyncCatalogClient, and register() workflow ([96927d4](https://github.com/chanzuckerberg/dataset-catalog/commit/96927d4ed066414382d278c325b9b0c400635b06))
* add CollectionClient and AsyncCollectionClient ([22f6945](https://github.com/chanzuckerberg/dataset-catalog/commit/22f6945e14f437c09ff2b98e120a7e5422452730))
* add dataset models and DatasetRef ([2833ccc](https://github.com/chanzuckerberg/dataset-catalog/commit/2833ccc427c7c4760c28a90b0a2254a04f45bf18))
* add DatasetClient and AsyncDatasetClient ([8b0ea32](https://github.com/chanzuckerberg/dataset-catalog/commit/8b0ea3272b2f6df4e55e055ad075dd1794255245))
* add governance, quality, and metadata models ([a183544](https://github.com/chanzuckerberg/dataset-catalog/commit/a183544446e8548b4bf5370822db1b136c4a4552))
* add lineage and collection models; complete models package ([ddf24c6](https://github.com/chanzuckerberg/dataset-catalog/commit/ddf24c6755ce0dad18525a33f565cb23dc2ec3ee))
* add LineageClient and AsyncLineageClient ([42c4cde](https://github.com/chanzuckerberg/dataset-catalog/commit/42c4cdefd6966ca5f3060ba17c18eaf4b02d67df))
* add pagination and asset models ([5d6c562](https://github.com/chanzuckerberg/dataset-catalog/commit/5d6c562a38c56264811212b40dc77b9cef0e773f))
* add RegistrationBuilder with fluent interface ([3bfbe32](https://github.com/chanzuckerberg/dataset-catalog/commit/3bfbe3223d1be7bcd2bf07b70501e58cd6229e41))
* add RegistrationRequest and LineageSpec ([47c317a](https://github.com/chanzuckerberg/dataset-catalog/commit/47c317a04fee721172c58ff51af8aeddea7665d2))
* Add support for create_or_update ([#13](https://github.com/chanzuckerberg/dataset-catalog/issues/13)) ([7d5943b](https://github.com/chanzuckerberg/dataset-catalog/commit/7d5943b545f9a30ba07002f0a5645f1faba433e8))
* Adding checksum generation support to client ([#12](https://github.com/chanzuckerberg/dataset-catalog/issues/12)) ([8313ab0](https://github.com/chanzuckerberg/dataset-catalog/commit/8313ab0da419fb51ef9d10ba1bf5af0fb4112e88))
* Base client features ([1da7cf6](https://github.com/chanzuckerberg/dataset-catalog/commit/1da7cf6ba6dacd8c7b2dcafa2196a351534c48d5))
* Base client features ([1da7cf6](https://github.com/chanzuckerberg/dataset-catalog/commit/1da7cf6ba6dacd8c7b2dcafa2196a351534c48d5))
* complete catalog_client rewrite with register() workflow ([47ecd46](https://github.com/chanzuckerberg/dataset-catalog/commit/47ecd468122104af94f578c4c66512ea18d319b4))
* init commit ([3377f12](https://github.com/chanzuckerberg/dataset-catalog/commit/3377f12a228234210c44b190cb47a3bb0c38b91f))
* rewrite exceptions with full hierarchy ([ed7c0f3](https://github.com/chanzuckerberg/dataset-catalog/commit/ed7c0f334fe44b59326fd8750368e3c9845f398b))
