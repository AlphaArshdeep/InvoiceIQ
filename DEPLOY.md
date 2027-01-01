# Host InvoiceIQ on Streamlit Community Cloud

This demo uses synthetic procurement records. Use synthetic PDFs only. Approvals and review actions live in a browser session. The app neither sends payment requests nor persists approvals to the CSV files.

## Publish the app

1. Extract the release ZIP. Put its contents in a GitHub repository with `app.py`, `requirements.txt`, `.streamlit/`, `src/`, `config/` and `data/` at the repository root. Check that the hidden `.streamlit/config.toml` file is included. Keep `.streamlit/secrets.toml` out of Git.
2. At [Streamlit Community Cloud](https://share.streamlit.io/), create an app from that repository. Choose the branch containing the files and set the main file path to `app.py`.
3. In **Advanced settings**, select Python 3.14 to match local testing. Leave Secrets empty for text extraction only. For image extraction, copy the template in `.streamlit/secrets.example.toml` into the Secrets field and enter your own API key and available model there.
4. Limit viewer access before enabling a shared API key. Image extraction uses the configured account's quota and sends the selected PDFs to an external service when the reviewer selects **Send for image extraction**.
5. Deploy and check the upload page. Test one synthetic digital invoice and one synthetic scan. Confirm that the scan waits for the explicit extraction action. A text-only deployment should show a configuration message for scans.

## Verify locally

Run from the extracted directory with a Python virtual environment active.

```powershell
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

The procurement snapshot comprises five CSV files in `data/` and matching settings in `config/rules.json`. Keep file names and capitalization intact. To update the hosted snapshot, review the changes and deploy the new files together.

See the [Community Cloud deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy) and [dependency guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies).
