//! The payout wallet of the IceRoot Node Tool: makes it, keeps its recovery phrase sealed in a file, and signs transfers.
//!
//! payout-signer new KEYFILE PASSFILE        make a wallet; prints {"address"}
//! payout-signer import KEYFILE PASSFILE     the same from a phrase on stdin; prints {"address"}
//! payout-signer phrase KEYFILE PASSFILE     prints {"address", "phrase"} for the owner's paper backup
//! payout-signer address KEYFILE PASSFILE    open the file; prints {"address"}
//! payout-signer sign KEYFILE PASSFILE       {"nonce","memo","max_fee","fees","outputs"} on stdin; prints {"id","hex","fee","nonce"}
//!
//! It opens no connection. Signatures are bound to the public testnet (src/testnet.json), so no other chain takes them.
//! An existing key file is never overwritten. Keys, derivation (the Desktop Wallet's first account of the phrase),
//! the file format and the transaction bytes are the IceRoot SDK's.

use std::error::Error;
use std::fs;
use std::io::{Read, Write};
use std::os::unix::fs::OpenOptionsExt;

use heartwood_crypto::transactions::registry::OperationKind;
use iceroot_keystore::{Payload, Preset, decrypt, encrypt};
use iceroot_sdk_core::amount::Amount;
use iceroot_sdk_core::keys::AccountOptions;
use iceroot_sdk_core::phrase::Mnemonic;
use iceroot_sdk_core::profile::{Hrp, IdDevnetOptions, Profile};
use iceroot_sdk_id::build::{Fee, IdBuilder};
use iceroot_sdk_id::{FeeSchedule, IdAccount, IdAddress, IdChain};
use serde::Deserialize;
use serde_json::json;
use zeroize::Zeroizing;

type Res<T> = Result<T, Box<dyn Error>>;
const NETWORK: &str = include_str!("testnet.json");

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Fees {
    min_fee: String,
    witness_allowance: u64,
    transfer: u64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    nonce: u64,
    memo: String,
    /// Base units. A fee above it is refused.
    max_fee: String,
    fees: Fees,
    /// (address, base units)
    outputs: Vec<(String, String)>,
}

fn chain() -> Res<IdChain> {
    Ok(IdChain::load(&Profile::id_devnet(IdDevnetOptions::default())?, NETWORK)?)
}

fn account(chain: &IdChain, phrase: &Mnemonic) -> Res<IdAccount> {
    Ok(IdAccount::from_phrase(chain.profile(), phrase, &AccountOptions::default())?)
}

fn password(path: &str) -> Res<Zeroizing<String>> {
    let text = Zeroizing::new(fs::read_to_string(path).map_err(|e| format!("{path}: {e}"))?);
    let line = text.trim();
    if line.len() < 16 {
        return Err("the passphrase file is empty or too short".into());
    }
    Ok(Zeroizing::new(line.to_owned()))
}

fn open(key: &str, pass: &str) -> Res<Mnemonic> {
    let bytes = fs::read(key).map_err(|e| format!("{key}: {e}"))?;
    let payload = decrypt(&bytes, &password(pass)?)?;
    Ok(Mnemonic::from_entropy(payload.secret_bytes())?)
}

fn save(key: &str, pass: &str, phrase: &Mnemonic) -> Res<()> {
    let sealed = encrypt(&Payload::bip39_entropy(phrase.entropy())?, &password(pass)?, Preset::Web)?;
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(key)
        .map_err(|e| format!("{key}: {e}"))?;
    file.write_all(&sealed)?;
    file.sync_all()?;
    // what was written opens again and holds the same phrase, before anyone pays into the address
    if open(key, pass)?.entropy() != phrase.entropy() {
        return Err("the key file does not open again".into());
    }
    Ok(())
}

fn stdin() -> Res<Zeroizing<String>> {
    let mut text = Zeroizing::new(String::new());
    std::io::stdin().read_to_string(&mut text)?;
    Ok(text)
}

fn sign(chain: &IdChain, from: &IdAccount, text: &str) -> Res<serde_json::Value> {
    let ask: Request = serde_json::from_str(text)?;
    let outputs = ask
        .outputs
        .iter()
        .map(|(to, amount)| Ok((IdAddress::parse(to, Hrp::Tice)?, Amount::from_base_units(amount.parse()?))))
        .collect::<Res<Vec<_>>>()?;
    let fees = FeeSchedule::new(ask.fees.min_fee.parse()?, ask.fees.witness_allowance)?
        .with_addon_bytes(OperationKind::Transfer, ask.fees.transfer)?;
    let draft = IdBuilder::new(chain, fees, from.address(), ask.nonce)?
        .with_memo(&ask.memo)?
        .with_fee(Fee::Floor)
        .transfer(&outputs)?;
    if draft.fee().base_units() > ask.max_fee.parse::<u128>()? {
        return Err(format!("the fee of {} is above the limit", draft.fee().base_units()).into());
    }
    let signed = draft.sign(&[(0, from.key())])?;
    Ok(json!({"id": signed.id_hex(), "hex": signed.to_hex(), "fee": signed.fee().base_units().to_string(), "nonce": ask.nonce}))
}

fn run() -> Res<serde_json::Value> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let [what, key, pass] = args.as_slice() else {
        return Err("usage: payout-signer new|import|address|phrase|sign KEYFILE PASSFILE".into());
    };
    let chain = chain()?;
    Ok(match what.as_str() {
        "new" => {
            let phrase = Mnemonic::generate()?;
            save(key, pass, &phrase)?;
            json!({"address": account(&chain, &phrase)?.address_text(Hrp::Tice)})
        }
        "import" => {
            let words = stdin()?;
            let words = Zeroizing::new(words.split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase());
            let phrase = Mnemonic::parse(&words)?;
            save(key, pass, &phrase)?;
            json!({"address": account(&chain, &phrase)?.address_text(Hrp::Tice)})
        }
        "address" => json!({"address": account(&chain, &open(key, pass)?)?.address_text(Hrp::Tice)}),
        "phrase" => {
            let phrase = open(key, pass)?;
            json!({"address": account(&chain, &phrase)?.address_text(Hrp::Tice), "phrase": phrase.phrase()})
        }
        "sign" => sign(&chain, &account(&chain, &open(key, pass)?)?, &stdin()?)?,
        _ => return Err("unknown command".into()),
    })
}

fn main() {
    match run() {
        Ok(answer) => println!("{answer}"),
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(1);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use iceroot_sdk_id::wire::{Authentication, CrossCheckPolicy, Sampling, mldsa};

    #[test]
    fn a_transfer_verifies_on_the_testnet_and_keeps_to_its_limits() {
        let chain = chain().unwrap();
        // the SDK's own address for this phrase is the Desktop Wallet's first account
        let phrase = Mnemonic::from_entropy(&[7; 32]).unwrap();
        let from = account(&chain, &phrase).unwrap();
        let to = from.address_text(Hrp::Tice);
        let outputs: Vec<_> = (1..=256).map(|n| json!([to, n.to_string()])).collect();
        let ask = |nonce: u64, max: &str| {
            json!({"nonce": nonce, "memo": "voter rewards 2027-01-02", "max_fee": max, "outputs": outputs,
                   "fees": {"min_fee": "31250000000000", "witness_allowance": 3000, "transfer": 85}})
            .to_string()
        };
        let policy = CrossCheckPolicy { transactions: Sampling { every: 1 }, consensus_objects: mldsa::AfterAccept };
        for nonce in [1, 2] {
            let got = sign(&chain, &from, &ask(nonce, "1000000000000000000")).unwrap();
            let bytes: Vec<u8> = got["hex"].as_str().unwrap().as_bytes().chunks(2)
                .map(|x| u8::from_str_radix(std::str::from_utf8(x).unwrap(), 16).unwrap()).collect();
            let tx = iceroot_sdk_id::build::IdTransaction::decode(&bytes, &Default::default()).unwrap();
            let record = Authentication::Key(from.key().public_key().clone());
            assert!(tx.verify(&chain, &record, &policy).is_ok());
            // tool/node_payout.py works the fee out by itself for the preview: 64 + memo + 34 + 48 n + witness
            let size = 64 + 24 + 34 + 48 * 256 + 3316 + if nonce == 1 { 1952 } else { 0 };
            assert_eq!(bytes.len(), size);
            assert_eq!(got["fee"], ((85 + (size as u128 - 3000).div_ceil(2)) * 31_250_000_000_000).to_string());
        }
        assert!(sign(&chain, &from, &ask(2, "1000")).is_err());
    }
}
