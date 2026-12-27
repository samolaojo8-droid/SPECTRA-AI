import asyncio
import json
import logging

from data.market_data import MarketDataClient, MarketDataError


logging.basicConfig(level=logging.ERROR)


def display_usage(data):
    print("\n========== SPECTRA-AI ==========")
    print("       OTCHARTS DIAGNOSTICS")
    print("================================")

    print(f"Plan: {data.get('planName', 'Unknown')}")
    print(f"Plan ID: {data.get('plan', 'Unknown')}")

    books = data.get("books", [])
    print(f"Available books: {', '.join(map(str, books)) or 'Unknown'}")

    requests = data.get("requests", {})

    if isinstance(requests, dict):
        print("\nREQUEST QUOTA")
        print(f"Used: {requests.get('used', 'Unknown')}")
        print(f"Quota: {requests.get('quota', 'Unknown')}")
        print(f"Remaining: {requests.get('remaining', 'Unknown')}")
        print(f"Reset: {requests.get('resets', 'Unknown')}")

    streams = data.get("streams", {})

    if isinstance(streams, dict):
        print("\nSTREAMING")
        print(f"Open streams: {streams.get('open', 'Unknown')}")
        print(f"Stream limit: {streams.get('limit', 'Unknown')}")
        print(
            "Instruments per stream: "
            f"{streams.get('instrumentsPerStream', 'Unknown')}"
        )

    print("\n================================")
    print("Diagnostic completed.")


async def main():
    client = MarketDataClient()

    try:
        print("Checking OTCharts account...")

        usage = await client.get_usage()

        display_usage(usage)

    except MarketDataError as error:
        print("\nDIAGNOSTIC FAILED")
        print(str(error))

    except Exception as error:
        print("\nUNEXPECTED ERROR")
        print(type(error).__name__)

    finally:
        if client.http_client is not None:
            await client.http_client.aclose()


if __name__ == "__main__":
    asyncio.run(main())