// Cria o usuário da aplicação com acesso só ao banco `aurora` (leitura e escrita).
// Roda uma única vez, quando o Mongo sobe com a pasta de dados vazia
// (/docker-entrypoint-initdb.d). Trocar a senha depois exige `db.changeUserPassword`.
// O usuário root fica só para administração (backup, restauração, manutenção).

const databaseName = process.env.AURORA_MONGODB_DATABASE || "aurora";
const appUser = process.env.AURORA_MONGO_APP_USER || "aurora_app";
const appPassword = process.env.AURORA_MONGO_APP_PASSWORD;

if (!appPassword) {
  throw new Error("AURORA_MONGO_APP_PASSWORD não definida");
}

const auroraDb = db.getSiblingDB(databaseName);
if (auroraDb.getUser(appUser) === null) {
  auroraDb.createUser({
    user: appUser,
    pwd: appPassword,
    roles: [{ role: "readWrite", db: databaseName }],
  });
  print(`usuário ${appUser} criado no banco ${databaseName}`);
}
