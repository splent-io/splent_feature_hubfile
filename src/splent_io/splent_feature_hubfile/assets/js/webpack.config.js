const path = require('path');

// webpack runs from the product root and a feature cannot add to the
// product's node_modules, so Dropzone ships in assets/vendor/npm, with its
// licence, and is resolved from there first.
module.exports = {
  entry: path.resolve(__dirname, './scripts.js'),
  output: {
    filename: 'hubfile.bundle.js',
    path: path.resolve(__dirname, '../dist'),
  },
  resolve: {
    modules: [path.resolve(__dirname, '../vendor/npm'), 'node_modules'],
    fallback: {
      fs: false,
    },
  },
  mode: 'development',
};
