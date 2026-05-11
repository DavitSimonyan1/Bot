"""BSC payment monitor — watches the merchant wallet for incoming USDT (BEP-20)
transfers and matches them to awaiting payments by exact amount.

How it works:
- We poll recent transfers to PAYMENT_WALLET_ADDRESS via the BSC RPC.
- For each transfer with amount equal to a payment's expected_amount, we mark
  the payment confirmed and store the tx hash.

Uniqueness: each payment gets a slightly different expected_amount (base price +
a few random "kopecks") so we can match by amount alone — no memo needed.

NOTE: This implementation uses public BSC RPC. For production use a dedicated
endpoint (QuickNode, Ankr) — public RPC has rate limits.
"""
import logging
from decimal import Decimal
from typing import Optional

from web3 import AsyncWeb3, AsyncHTTPProvider
from web3.exceptions import Web3Exception

from bot.config import settings
from bot.database import async_session
from bot.database.repositories import payment_repo


logger = logging.getLogger(__name__)


# USDT BEP-20 has 18 decimals (NOT 6 like USDT on Ethereum)
USDT_DECIMALS = 18

# Standard ERC-20 Transfer event signature
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

ERC20_ABI = [
    {
        "anonymous": False,
        "inputs": [
            {"indexed": True, "name": "from", "type": "address"},
            {"indexed": True, "name": "to", "type": "address"},
            {"indexed": False, "name": "value", "type": "uint256"},
        ],
        "name": "Transfer",
        "type": "event",
    }
]


class PaymentMonitor:
    def __init__(self):
        self.w3: Optional[AsyncWeb3] = None
        self.last_block: Optional[int] = None

    async def _ensure_web3(self) -> AsyncWeb3:
        if self.w3 is None:
            self.w3 = AsyncWeb3(AsyncHTTPProvider(settings.BSC_RPC_URL))
        return self.w3

    async def initialize(self) -> None:
        """Set last_block to current head so we don't process historic events."""
        if not settings.PAYMENT_WALLET_ADDRESS:
            logger.warning("PAYMENT_WALLET_ADDRESS is not set — monitor will not run.")
            return
        w3 = await self._ensure_web3()
        try:
            self.last_block = await w3.eth.block_number
            logger.info("Payment monitor initialized at block %s", self.last_block)
        except Web3Exception as exc:
            logger.error("Failed to fetch BSC block number: %s", exc)

    async def poll_once(self) -> int:
        """Check new blocks for matching transfers. Returns count of confirmed payments."""
        if not settings.PAYMENT_WALLET_ADDRESS or self.last_block is None:
            return 0

        w3 = await self._ensure_web3()
        try:
            current_block = await w3.eth.block_number
        except Web3Exception as exc:
            logger.error("BSC head fetch failed: %s", exc)
            return 0

        if current_block <= self.last_block:
            return 0

        from_block = self.last_block + 1
        # cap window so a single poll doesn't grow unbounded
        to_block = min(current_block, from_block + 500)

        wallet = settings.PAYMENT_WALLET_ADDRESS
        usdt_contract = settings.USDT_BEP20_CONTRACT

        try:
            wallet_topic = "0x" + wallet.lower().replace("0x", "").rjust(64, "0")
            logs = await w3.eth.get_logs({
                "address": w3.to_checksum_address(usdt_contract),
                "topics": [TRANSFER_TOPIC, None, wallet_topic],
                "fromBlock": from_block,
                "toBlock": to_block,
            })
        except Web3Exception as exc:
            logger.error("BSC get_logs failed: %s", exc)
            return 0

        confirmed = 0
        for log in logs:
            amount_raw = int(log["data"].hex() if isinstance(log["data"], bytes) else log["data"], 16)
            amount_decimal = Decimal(amount_raw) / (Decimal(10) ** USDT_DECIMALS)
            tx_hash = log["transactionHash"].hex() if hasattr(log["transactionHash"], "hex") else log["transactionHash"]

            # match against awaiting payments
            async with async_session() as session:
                # Try exact match (4 decimal precision)
                amount_4dp = float(round(amount_decimal, 4))
                payment = await payment_repo.find_payment_by_amount(session, amount_4dp)
                if payment:
                    await payment_repo.confirm_payment(session, payment.id, tx_hash)
                    logger.info(
                        "Payment %s confirmed by tx %s (amount %s)",
                        payment.id, tx_hash, amount_4dp
                    )
                    confirmed += 1

        self.last_block = to_block
        return confirmed


# Singleton instance
monitor = PaymentMonitor()
