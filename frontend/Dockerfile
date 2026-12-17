FROM node:22-alpine

WORKDIR /app/frontend

COPY package*.json ./
RUN npm ci

COPY . .

ARG BENCH_BACKEND_ORIGIN=http://backend:8000
ARG NEXT_PUBLIC_API_BASE=
ENV BENCH_BACKEND_ORIGIN=${BENCH_BACKEND_ORIGIN} \
    NEXT_PUBLIC_API_BASE=${NEXT_PUBLIC_API_BASE}

RUN npm run build

EXPOSE 3000

CMD ["npm", "run", "start", "--", "-H", "0.0.0.0", "-p", "3000"]
