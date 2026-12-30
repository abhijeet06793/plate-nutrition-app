# Plate Nutrition App 🥗

A beautiful, phone-first web app in simple English.

Take a photo of your plate. The app finds the foods and shows nutrition details, a health score, good points, simple action tips, and healthier swaps.

You can also add a fridge photo or write your ingredients. The app then gives 3 healthy meals you can make, with time, calories, protein, and easy steps.

## Important: two versions

There are two versions of this project:

1. **Muse space version:** This version runs inside Muse. It uses Muse's built-in multimodal model. Multimodal means the model can read both words and photos.
2. **This GitHub copy:** This is a standalone copy. Standalone means it can run outside Muse. It does **not** use Muse's built-in model. To run it, you must add the API key and name of your chosen advanced multimodal model.

Abhijeet will choose the advanced multimodal model later. Until the model is set up, this GitHub copy will show a clear error. It will never show fake nutrition results.

## Features

### Scan Plate

- Take a plate photo with the phone camera.
- Choose a plate photo from the phone.
- Or write what you ate.
- See foods and estimated portions.
- See calories, protein, carbs, fat, fibre, and sugar.
- See a health score out of 100.
- See good points.
- See 3 simple action tips.
- See healthier food swaps.

### Fridge

- Take a fridge photo.
- Choose a fridge photo.
- Tap common ingredients.
- Or write your ingredients.
- Get 3 healthy meal ideas.
- See cooking time, calories, and protein.
- Follow easy cooking steps.

### History

- Plate and fridge results save in the browser on the same phone or computer.
- See today's calories, protein, and meal count.
- Change your daily calorie and protein goals.
- Open old results.
- Delete old results.
- The app starts empty. There is no dummy data.

## What you need

- Node.js 18 or newer.
- An API key for an OpenAI-compatible multimodal chat model.
- The model name.
- The model provider's base URL, if it is not OpenAI.

OpenAI-compatible means the provider uses the same basic API style as OpenAI's chat completions API. The model must support image input for photo scans.

## Run the app

Open a terminal in this project folder.

Copy the example settings file:

```bash
cp .env.example .env
```

Open `.env` and add your own values:

```env
MODEL_API_KEY=your_api_key_here
MODEL_NAME=your_model_name_here
MODEL_BASE_URL=https://api.openai.com/v1
PORT=3000
```

Then start the app:

```bash
npm start
```

Open this address in your browser:

```text
http://127.0.0.1:3000
```

There are no packages to install. The server uses only Node.js built-in tools.

## Model settings

| Setting | Meaning |
| --- | --- |
| `MODEL_API_KEY` | Your secret API key. Keep it only in `.env` on the server. |
| `MODEL_NAME` | The exact model name from your provider. |
| `MODEL_BASE_URL` | The provider API base URL. The server adds `/chat/completions` if needed. |
| `PORT` | The local port. `3000` is the default. |

Never put the API key in `public/app.js`. Never commit `.env` to GitHub. The included `.gitignore` already ignores `.env`.

If `MODEL_API_KEY` or `MODEL_NAME` is missing, the app returns this kind of clear error:

> The AI model is not set up yet. Add MODEL_API_KEY and MODEL_NAME in the server .env file, then restart the app.

## Check the code

Run the syntax check:

```bash
npm run check
```

Check that the server is running:

```text
http://127.0.0.1:3000/api/health
```

The health check only says whether the model settings are present. It does not show the API key.

## API

### `POST /api/analyze-plate`

Send a photo, written meal, or both:

```json
{
  "imageDataUrl": "data:image/jpeg;base64,...",
  "description": "2 roti, dal, sabzi and salad"
}
```

### `POST /api/fridge-meals`

Send a photo, ingredients, or both:

```json
{
  "imageDataUrl": "data:image/jpeg;base64,...",
  "ingredients": "eggs, spinach, paneer, tomato"
}
```

The browser sends the photo to this app's Node server. The Node server then calls the model provider. The API key stays on the server.

## Project structure

```text
plate-nutrition-app/
├── public/
│   ├── app.js        # Phone app screens and local history
│   ├── index.html    # App page
│   └── styles.css    # App design
├── .env.example      # Example settings, with no secrets
├── .gitignore        # Keeps .env and local files out of GitHub
├── package.json      # Start and check commands
├── README.md         # This file
└── server.js         # Small Node server and model API calls
```

## Privacy and safety notes

- History and goals save in browser local storage on the user's device.
- A photo is sent to the model provider only when the user asks for a scan.
- Nutrition numbers from a photo or words are a close guess.
- The app is not a medical report and does not give medical advice.
- For a public deployment, use HTTPS, add rate limits, and review your model provider's privacy rules.

## Next steps

- Choose the advanced multimodal model.
- Add its key, model name, and base URL in `.env`.
- Test with real plate and fridge photos.
- Later, build a native iOS app if needed.
