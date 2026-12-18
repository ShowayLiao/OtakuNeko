import original from "./playwright.inspector.config";

const offlineInspectorConfig = {
  ...original,
  use: {
    ...original.use,
    launchOptions: {
      ...original.use?.launchOptions,
      args: [
        "--disable-background-networking",
        "--disable-quic",
        "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
        "--proxy-server=127.0.0.1:1",
        "--proxy-bypass-list=localhost;127.0.0.1;[::1]",
      ],
    },
  },
};

export default offlineInspectorConfig;
