# BaseScope API — Web-to-Markdown + Base Mainnet USDC Checkout

Zero-dependency Python 3.12 micro-SaaS service with built-in **Base Mainnet (Chain ID 8453) Native USDC** on-chain payment verification and automatic API key issuance.

## Configuration
- **Merchant Address**: `0xb77749a2795460F668773E06B726c66b860c5390`
- **Network**: Base Mainnet (`8453`)
- **Accepted Token**: Native USDC (`0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913`, 6 decimals)
- **Pricing**:
  - `starter`: 5 USDC → 1,000 API calls
  - `pro`: 19 USDC → 10,000 API calls

## Run Locally
```bash
python -m app.server
```
Open `http://localhost:8787` in your browser.

## Run Tests
```bash
python -m unittest discover -s tests -v
```
