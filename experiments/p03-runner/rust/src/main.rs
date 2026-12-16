//! Composition root: read one replay file, run it, print canonical JSON lines.

mod contract;
mod domain;
mod proposer;
mod replay;
mod run;

use std::io::{Read, Write};
use std::process::ExitCode;

const USAGE: &str = "usage: p03-runner [--repeat N] CASE_FILE\n";

fn process(data: &[u8]) -> (u8, String) {
    match contract::parse(data) {
        Err(error) => (2, error.encode()),
        Ok(replay) => {
            let target = replay::ReplayTarget::new(&replay.observations);
            let events = run::run(
                &replay.task,
                &mut proposer::ScriptedProposer,
                target,
                replay.header.attempt,
            );
            (0, contract::encode(&replay.header, &events))
        }
    }
}

fn main() -> ExitCode {
    let mut args: Vec<String> = std::env::args().skip(1).collect();
    let mut repeat: u64 = 1;
    if args.len() == 3
        && args[0] == "--repeat"
        && args[1].bytes().all(|b| b.is_ascii_digit())
        && let Ok(n @ 1..) = args[1].parse::<u64>()
    {
        repeat = n;
        args.drain(..2);
    }
    if args.len() != 1 {
        eprint!("{USAGE}");
        return ExitCode::from(64);
    }
    // Read at most one byte past the limit so an oversized input is never fully loaded.
    let mut data = Vec::new();
    let read = std::fs::File::open(&args[0]).and_then(|file| {
        file.take(contract::MAX_INPUT_BYTES as u64 + 1)
            .read_to_end(&mut data)
    });
    if let Err(error) = read {
        eprintln!("cannot read case file: {error}");
        return ExitCode::from(66);
    }
    // Warm mode repeats parse, validation, run and encoding on the same bytes in-process.
    let (mut code, mut output) = process(&data);
    for _ in 1..repeat {
        (code, output) = process(&data);
    }
    std::io::stdout()
        .lock()
        .write_all(output.as_bytes())
        .expect("stdout");
    ExitCode::from(code)
}
