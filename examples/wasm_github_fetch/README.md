## Example usage of Reqwest from WASM

Install the published wasm-pack CLI and the example's JavaScript dependencies:

    cargo install wasm-pack --version 0.15.2 --locked
    npm ci

Then build and serve the example locally with:

    npm run serve

and then visiting http://localhost:8080 in a browser runs the example. Read the result in the browser console.

Run `npm run build` to create the static files in `dist/`.


This example is loosely based off of [this example](https://github.com/rustwasm/wasm-bindgen/blob/master/examples/fetch/src/lib.rs), an example usage of `fetch` from `wasm-bindgen`.
