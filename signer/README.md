# payout-signer

The payout wallet of the [voter rewards](../tool/README.md#voter-rewards). It runs on the relay's server next to
`tool/node_payout.py`, which decides what to pay. This program only keeps the wallet and signs transfers; it opens no connection.

- Keys, recovery phrase, key file format and transaction bytes come from the IceRoot SDK
  ([sdk-rust](https://github.com/iceroot-network/sdk-rust), pinned to one commit in `Cargo.toml`).
- The address is the one that the Desktop Wallet shows as the first account of the same recovery phrase.
- Signatures are bound to the public testnet (`src/testnet.json`, the network file of heartwood-core), so they are worth nothing on another chain.
- It refuses a fee above the limit it is given, and never overwrites a key file.

Build it for the apps (Linux, x86-64):

```
sudo apt-get install musl-tools && rustup target add x86_64-unknown-linux-musl
cargo test && cargo build --release --target x86_64-unknown-linux-musl
cp target/x86_64-unknown-linux-musl/release/payout-signer ../tool/
```

`.github/workflows/signer.yml` does the same for the test builds and the releases.
